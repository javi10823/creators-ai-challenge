"""The only code that creates the creator's offers and agreements (rule 5.1).

Both functions run inside the caller's transaction and follow the same shape:

  1. take the creator lock, then the conversation lock (always this order)
  2. read the CURRENT profile, commitments and approvals
  3. authorize(): pure decision
  4. only if authorized, write the offer/agreement and the outgoing message together

Because the lock is shared with profile edits, "the creator changed their floor while the
agent was drafting" cannot slip through: the decision is re-made at write time.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.authorize import Authorization, authorize
from app.domain.categories import canon
from app.domain.compare import brand_is_strictly_better
from app.domain.terms import Terms, terms_hash
from app.models import Agreement, Message, Offer
from app.services.approvals import load_approvals
from app.services.conversations import TERMINAL_STATUSES, add_message, lock_conversation
from app.services.profile import FRESH, get_current_profile, load_commitments, today_default


@dataclass
class CommitResult:
    ok: bool
    reason: str = ""  # machine-readable when not ok
    authorization: Authorization | None = None
    offer_id: uuid.UUID | None = None
    agreement_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    created: bool = True  # False when an identical commit already existed (retry)


def _reject(reason: str, auth: Authorization | None = None) -> CommitResult:
    return CommitResult(ok=False, reason=reason, authorization=auth)


async def record_brand_offer(
    session: AsyncSession, conversation_id: uuid.UUID, terms: Terms
) -> Offer:
    """Store what the brand is asking/offering. This is NOT a commitment of the creator, so
    it needs no authorization; it is the baseline the agent must not counter below."""
    conv = await lock_conversation(session, conversation_id)
    await session.execute(
        update(Offer)
        .where(Offer.conversation_id == conversation_id, Offer.author == "brand")
        .values(superseded=True)
    )
    total = terms.total()
    offer = Offer(
        conversation_id=conversation_id,
        author="brand",
        terms=terms.model_dump(mode="json"),
        terms_hash=terms_hash(terms),
        total=total,
    )
    session.add(offer)
    if conv.first_brand_offer is None and total is not None and total > Decimal(0):
        conv.first_brand_offer = total
    await session.flush()
    return offer


async def _brand_category(session: AsyncSession, conversation_id: uuid.UUID) -> str | None:
    """The category of the brand's latest live offer, as extracted from its own words."""
    offer = await session.scalar(
        select(Offer)
        .where(
            Offer.conversation_id == conversation_id,
            Offer.author == "brand",
            Offer.superseded.is_(False),
        )
        .order_by(Offer.created_at.desc())
        .limit(1)
        .execution_options(**FRESH)
    )
    return (offer.terms or {}).get("category") if offer is not None else None


async def commit_offer(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    terms: Terms,
    message_text: str,
    today: date | None = None,
    upto_seq: int | None = None,
) -> CommitResult:
    """Make an offer to the brand on the creator's behalf. Writes nothing unless authorized.
    `upto_seq` is the last brand message this offer answers: if the brand wrote after it, the
    offer is stale ("stale_brand_message") and the caller must read the newer message first."""
    today = today or today_default()
    conv = await lock_conversation(session, conversation_id)
    if conv.status in TERMINAL_STATUSES:
        return _reject("conversation_not_open")
    if upto_seq is not None:
        newer = await session.scalar(
            select(func.max(Message.seq)).where(
                Message.conversation_id == conversation_id, Message.role == "brand"
            )
        )
        if newer is not None and newer > upto_seq:
            return _reject("stale_brand_message")

    version, profile = await get_current_profile(session, conv.creator_id)
    commitments = await load_commitments(session, conv.creator_id)
    approvals = await load_approvals(session, conversation_id)
    auth = authorize(terms, profile, commitments, approvals, today)
    if not auth.ok:
        return _reject("not_authorized", auth)

    h = auth.terms_hash
    brand_cat = await _brand_category(session, conversation_id)
    if brand_cat and (not terms.category or canon(terms.category) != canon(brand_cat)):
        # The model chose the category of OUR offer. It must be the brand's category: filing a
        # supplements brand under "fitness apps" would dodge the creator's approval rule.
        return _reject("category_mismatch", auth)
    existing = await session.scalar(
        select(Offer)
        .where(
            Offer.conversation_id == conversation_id,
            Offer.author == "agent",
            Offer.terms_hash == h,
            Offer.superseded.is_(False),
        )
        .execution_options(**FRESH)
    )
    if existing is not None:
        # Same terms already on the table. After a crash-retry our message pointing at this offer
        # is already stored after the brand's last message, and nothing is added. Otherwise the
        # brand must still get a reply ("final answer?" and we hold the number; or the creator
        # turned down a change while the brand waited on our holding message): a plain text
        # message that points at the same offer. No new commitment is made.
        last_brand_seq = await session.scalar(
            select(func.max(Message.seq)).where(
                Message.conversation_id == conversation_id, Message.role == "brand"
            )
        )
        already_sent = await session.scalar(
            select(Message.id)
            .where(
                Message.conversation_id == conversation_id,
                Message.role == "agent",
                Message.offer_id == existing.id,
                Message.seq > (last_brand_seq or 0),
            )
            .limit(1)
        )
        if already_sent is None:
            msg = await add_message(
                session, conversation_id, role="agent", content=message_text, offer_id=existing.id
            )
            conv.status = "awaiting_brand"
            await session.flush()
            return CommitResult(
                True, authorization=auth, offer_id=existing.id, message_id=msg.id, created=False
            )
        return CommitResult(True, authorization=auth, offer_id=existing.id, created=False)

    brand_offer = await session.scalar(
        select(Offer)
        .where(
            Offer.conversation_id == conversation_id,
            Offer.author == "brand",
            Offer.superseded.is_(False),
        )
        .execution_options(**FRESH)
    )
    if brand_offer is not None and brand_is_strictly_better(
        Terms.model_validate(brand_offer.terms), terms
    ):
        return _reject("worse_than_brand_offer", auth)

    await session.execute(
        update(Offer)
        .where(Offer.conversation_id == conversation_id, Offer.author == "agent")
        .values(superseded=True)
    )
    offer = Offer(
        conversation_id=conversation_id,
        author="agent",
        terms=terms.model_dump(mode="json"),
        terms_hash=h,
        total=terms.total(),
        profile_version=version,
    )
    session.add(offer)
    await session.flush()
    msg = await add_message(
        session,
        conversation_id,
        role="agent",
        content=message_text,
        kind="offer_card",
        offer_id=offer.id,
    )
    conv.status = "awaiting_brand"
    await session.flush()
    return CommitResult(True, authorization=auth, offer_id=offer.id, message_id=msg.id)


async def commit_agreement(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    offer_id: uuid.UUID,
    acceptance_message_id: uuid.UUID,
    message_text: str,
    today: date | None = None,
) -> CommitResult:
    """Close the deal. Requires: one of OUR offers still on the table, a clean acceptance of
    exactly that offer by the brand, and terms that are authorized under the rules and
    approvals in force right now (not when the offer was made)."""
    today = today or today_default()
    conv = await lock_conversation(session, conversation_id)

    already = await session.scalar(
        select(Agreement)
        .where(Agreement.conversation_id == conversation_id)
        .execution_options(**FRESH)
    )
    if already is not None:
        same = already.offer_id == offer_id
        return CommitResult(
            same,
            "" if same else "already_closed",
            agreement_id=already.id,
            created=False,
        )
    if conv.status in TERMINAL_STATUSES:
        return _reject("conversation_not_open")

    offer = await session.get(Offer, offer_id, populate_existing=True)
    if (
        offer is None
        or offer.conversation_id != conversation_id
        or offer.author != "agent"
        or offer.superseded
    ):
        return _reject("offer_not_current")

    accept = await session.get(Message, acceptance_message_id, populate_existing=True)
    if (
        accept is None
        or accept.conversation_id != conversation_id
        or accept.role != "brand"
        or accept.intent != "accept_clean"
        or accept.refers_offer_id != offer_id
    ):
        return _reject("no_clean_acceptance")
    # The acceptance must come after our offer card, and the brand must not have said
    # anything since (a later message may be a retraction or a new counter).
    card_seq = await session.scalar(
        select(func.max(Message.seq)).where(
            Message.conversation_id == conversation_id,
            Message.offer_id == offer_id,
            Message.kind == "offer_card",
        )
    )
    later_brand = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.role == "brand",
            Message.seq > accept.seq,
        )
    )
    if card_seq is None or accept.seq < card_seq or later_brand:
        return _reject("acceptance_not_current")

    terms = Terms.model_validate(offer.terms)
    version, profile = await get_current_profile(session, conv.creator_id)
    commitments = await load_commitments(session, conv.creator_id)
    approvals = await load_approvals(session, conversation_id)
    auth = authorize(terms, profile, commitments, approvals, today, closing=True)
    if not auth.ok:
        return _reject("not_authorized", auth)

    total = terms.total()
    if total is None:  # unreachable once authorized (content_fee is required), kept as a guard
        return _reject("incomplete_terms", auth)

    agreement = Agreement(
        conversation_id=conversation_id,
        offer_id=offer_id,
        acceptance_message_id=acceptance_message_id,
        terms=offer.terms,
        terms_hash=offer.terms_hash,
        total=total,
        first_brand_offer=conv.first_brand_offer,
        profile_version=version,
        approval_ids=[str(a) for a in auth.used_approvals],
    )
    session.add(agreement)
    await session.flush()
    msg = await add_message(session, conversation_id, role="agent", content=message_text)
    conv.status = "closed"
    await session.flush()
    return CommitResult(
        True,
        authorization=auth,
        agreement_id=agreement.id,
        message_id=msg.id,
        offer_id=offer_id,
    )
