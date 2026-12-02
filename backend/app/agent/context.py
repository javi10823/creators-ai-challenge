"""Everything a node needs to know, read fresh from the domain tables (never from the
checkpoint): the tables are the source of truth."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.authorize import ApprovalView
from app.domain.policy import Commitment
from app.domain.profile import ProfileData
from app.domain.terms import Terms
from app.models import Conversation, Creator, Message, Offer
from app.services.approvals import load_approvals
from app.services.deal_sheet import get_brand_terms
from app.services.profile import FRESH, get_current_profile, load_commitments


@dataclass
class MsgView:
    id: uuid.UUID
    seq: int
    role: str
    kind: str
    content: str
    intent: str | None = None


@dataclass
class Ctx:
    conversation_id: uuid.UUID
    creator_id: uuid.UUID
    creator_name: str
    brand_name: str
    status: str
    last_processed_seq: int
    first_brand_offer: str | None
    profile_version: int
    profile: ProfileData
    messages: list[MsgView]
    brand_terms: Terms | None
    offer_id: uuid.UUID | None  # our current (not superseded) offer
    offer_terms: Terms | None
    commitments: list[Commitment]
    approvals: list[ApprovalView]
    today: date
    unprocessed: list[MsgView] = field(default_factory=list)
    past_offer_numbers: list[Decimal] = field(default_factory=list)  # amounts we already stated
    # The brand changed its terms since our current offer (or we have none yet). A good
    # manager does not negotiate against themselves: no lower fee until the brand moves.
    brand_moved: bool = True

    @property
    def creator_first_name(self) -> str:
        return self.creator_name.split()[0]


async def load_ctx(session: AsyncSession, conversation_id: uuid.UUID) -> Ctx:
    conv = await session.scalar(
        select(Conversation).where(Conversation.id == conversation_id).execution_options(**FRESH)
    )
    if conv is None:
        raise LookupError(f"conversation {conversation_id} not found")
    creator = await session.get(Creator, conv.creator_id)
    version, profile = await get_current_profile(session, conv.creator_id)
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.seq)
            .execution_options(**FRESH)
        )
    ).all()
    msgs = [MsgView(m.id, m.seq, m.role, m.kind, m.content, m.intent) for m in rows]
    offer = await session.scalar(
        select(Offer)
        .where(
            Offer.conversation_id == conversation_id,
            Offer.author == "agent",
            Offer.superseded.is_(False),
        )
        .execution_options(**FRESH)
    )
    past = (
        await session.scalars(
            select(Offer)
            .where(Offer.conversation_id == conversation_id, Offer.author == "agent")
            .execution_options(**FRESH)
        )
    ).all()
    latest_brand = await session.scalar(
        select(Offer.created_at)
        .where(Offer.conversation_id == conversation_id, Offer.author == "brand")
        .order_by(Offer.created_at.desc())
        .limit(1)
    )
    brand_moved = offer is None or (latest_brand is not None and latest_brand > offer.created_at)
    past_numbers: list[Decimal] = []
    for o in past:
        t = Terms.model_validate(o.terms)
        past_numbers += [
            v for v in (t.content_fee, t.usage.fee, t.exclusivity.fee, t.total()) if v is not None
        ]
    return Ctx(
        conversation_id=conversation_id,
        creator_id=conv.creator_id,
        creator_name=creator.name,
        brand_name=conv.brand_name,
        status=conv.status,
        last_processed_seq=conv.last_processed_seq,
        first_brand_offer=str(conv.first_brand_offer)
        if conv.first_brand_offer is not None
        else None,
        profile_version=version,
        profile=profile,
        messages=msgs,
        brand_terms=await get_brand_terms(session, conversation_id),
        offer_id=offer.id if offer else None,
        offer_terms=Terms.model_validate(offer.terms) if offer else None,
        commitments=await load_commitments(session, conv.creator_id),
        approvals=await load_approvals(session, conversation_id),
        today=get_settings().today(),
        unprocessed=[m for m in msgs if m.role == "brand" and m.seq > conv.last_processed_seq],
        past_offer_numbers=past_numbers,
        brand_moved=brand_moved,
    )
