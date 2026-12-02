"""Read models for the API. Everything here is a query plus a projection; nothing writes."""

import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.card import offer_card
from app.domain.inbox_score import place
from app.domain.pricing import content_range
from app.domain.terms import Presence, Terms
from app.models import (
    AgentEvent,
    Agreement,
    Conversation,
    Creator,
    Escalation,
    Input,
    Message,
    Offer,
)
from app.schemas import (
    ActiveInput,
    AgreementAggregate,
    AgreementBrief,
    AgreementOut,
    AgreementsOut,
    ConversationOut,
    CreatorRef,
    EscalationOut,
    InboxItem,
    InboxOut,
    MessageOut,
    MetricsOut,
    TraceEventOut,
)
from app.services.deal_sheet import get_brand_terms, public_sheet
from app.services.profile import FRESH, Profiles, get_current_profile

TWO = Decimal("0.01")


def uplift_multiple(first: Decimal | None, final: Decimal) -> str | None:
    """ "2.50" means the agent closed at 2.5x the brand's first money offer."""
    if first is None or first <= 0:
        return None
    return str((final / first).quantize(TWO, rounding=ROUND_HALF_UP))


class NotFound(LookupError):
    """A read for something that does not exist. The API layer turns it into a 404."""


async def creator_or_404(session: AsyncSession, creator_id: uuid.UUID) -> Creator:
    creator = await session.get(Creator, creator_id)
    if creator is None:
        raise NotFound("Unknown creator.")
    return creator


async def conversation_or_404(session: AsyncSession, conversation_id: uuid.UUID) -> Conversation:
    conv = await session.scalar(
        select(Conversation).where(Conversation.id == conversation_id).execution_options(**FRESH)
    )
    if conv is None:
        raise NotFound("Unknown conversation.")
    return conv


def _scope(terms: Terms) -> tuple:
    usage = terms.usage.days or 0 if terms.usage.status == Presence.REQUESTED else 0
    excl = terms.exclusivity.days or 0 if terms.exclusivity.status == Presence.REQUESTED else 0
    return (tuple((x.key, x.quantity) for x in terms.lines), usage, excl)


async def conversation_detail(session: AsyncSession, conversation_id: uuid.UUID) -> ConversationOut:
    conv = await conversation_or_404(session, conversation_id)
    creator = await session.get(Creator, conv.creator_id)
    profiles = Profiles(session, conv.creator_id)
    rows = (
        await session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.seq)
            .execution_options(**FRESH)
        )
    ).all()
    offers = {
        o.id: o
        for o in (
            await session.scalars(select(Offer).where(Offer.conversation_id == conversation_id))
        ).all()
    }
    messages = []
    for m in rows:
        card = None
        if m.kind == "offer_card" and m.offer_id in offers:
            offer = offers[m.offer_id]
            card = offer_card(
                Terms.model_validate(offer.terms), await profiles.get(offer.profile_version)
            )
        messages.append(
            MessageOut(
                id=m.id,
                seq=m.seq,
                role=m.role,
                kind=m.kind,
                content=m.content,
                created_at=m.created_at,
                card=card,
            )
        )
    agreement = await session.scalar(
        select(Agreement).where(Agreement.conversation_id == conversation_id)
    )
    pending = await session.scalar(
        select(func.count())
        .select_from(Escalation)
        .where(Escalation.conversation_id == conversation_id, Escalation.status == "pending")
    )
    running = await session.scalar(
        select(Input)
        .where(
            Input.conversation_id == conversation_id, Input.status.in_(["pending", "processing"])
        )
        .order_by(Input.created_at.desc())
        .limit(1)
        .execution_options(**FRESH)
    )
    return ConversationOut(
        id=conv.id,
        creator=CreatorRef(id=creator.id, name=creator.name, slug=creator.slug),
        brand_name=conv.brand_name,
        status=conv.status,
        awaiting_creator=bool(pending),
        messages=messages,
        deal_sheet=await public_sheet(session, conversation_id),
        agreement=(
            AgreementBrief(
                id=agreement.id,
                total=agreement.total,
                first_brand_offer=agreement.first_brand_offer,
                uplift=uplift_multiple(agreement.first_brand_offer, agreement.total),
                created_at=agreement.created_at,
            )
            if agreement
            else None
        ),
        last_seq=rows[-1].seq if rows else 0,
        active_input=(
            ActiveInput(input_id=running.id, after_seq=rows[-1].seq if rows else 0)
            if running
            else None
        ),
    )


def _known_facts(t: Terms | None) -> int:
    if t is None:
        return 0
    return sum(
        [bool(t.lines), t.content_fee is not None, t.go_live is not None, t.category is not None]
    )


async def inbox(session: AsyncSession, creator_id: uuid.UUID) -> InboxOut:
    await creator_or_404(session, creator_id)
    _, profile = await get_current_profile(session, creator_id)
    convs = (
        await session.scalars(
            select(Conversation)
            .where(Conversation.creator_id == creator_id)
            .execution_options(**FRESH)
        )
    ).all()
    now = datetime.now(UTC)
    items: list[tuple[Any, InboxItem]] = []
    for c in convs:
        brand_terms = await get_brand_terms(session, c.id)
        offers = (
            await session.scalars(
                select(Offer).where(Offer.conversation_id == c.id, Offer.superseded.is_(False))
            )
        ).all()
        brand_offer = next((o.total for o in offers if o.author == "brand"), None)
        our_offer = next((o.total for o in offers if o.author == "agent"), None)
        last = await session.scalar(
            select(Message.content)
            .where(Message.conversation_id == c.id)
            .order_by(Message.seq.desc())
            .limit(1)
        )
        pending = await session.scalar(
            select(func.count())
            .select_from(Escalation)
            .where(Escalation.conversation_id == c.id, Escalation.status == "pending")
        )
        if brand_terms and brand_terms.lines:
            est = content_range(profile, brand_terms.lines).list_total
        else:
            est = brand_offer or Decimal(0)
        updated = c.updated_at if c.updated_at.tzinfo else c.updated_at.replace(tzinfo=UTC)
        p = place(
            status=c.status,
            pending_escalation=bool(pending),
            estimated_value=est,
            known_facts=_known_facts(brand_terms),
            hours_waiting=(now - updated).total_seconds() / 3600,
            filtered_reason=c.filtered_reason,
        )
        items.append(
            (
                p,
                InboxItem(
                    id=c.id,
                    brand_name=c.brand_name,
                    status=c.status,
                    bucket=p.bucket,
                    priority_score=f"{p.score:.0f}",
                    priority_reason=p.reason,
                    needs_attention=p.bucket == "attention",
                    brand_offer=brand_offer,
                    our_offer=our_offer,
                    filtered_reason=c.filtered_reason,
                    last_message=(last or "")[:140],
                    updated_at=c.updated_at,
                ),
            )
        )
    order = {"attention": 0, "active": 1, "done": 2}
    main = sorted(
        (x for x in items if x[0].bucket != "filtered"),
        key=lambda x: (order[x[0].bucket], -x[0].score),
    )
    filtered = sorted(
        (x for x in items if x[0].bucket == "filtered"), key=lambda x: x[1].updated_at, reverse=True
    )
    return InboxOut(items=[i for _, i in main], filtered=[i for _, i in filtered])


async def escalations(
    session: AsyncSession, creator_id: uuid.UUID, status: str | None
) -> list[EscalationOut]:
    await creator_or_404(session, creator_id)
    _, profile = await get_current_profile(session, creator_id)
    q = (
        select(Escalation, Conversation.brand_name)
        .join(Conversation, Conversation.id == Escalation.conversation_id)
        .where(Conversation.creator_id == creator_id)
        .order_by(Escalation.created_at.desc())
        .execution_options(**FRESH)
    )
    if status:
        q = q.where(Escalation.status == status)
    out: list[EscalationOut] = []
    for esc, brand in (await session.execute(q)).all():
        raw = esc.proposal.get("terms")
        terms = Terms.model_validate(raw) if raw else None
        out.append(
            EscalationOut(
                id=esc.id,
                conversation_id=esc.conversation_id,
                brand_name=brand,
                kind=esc.kind,
                status=esc.status,
                brand_quote=esc.brand_quote,
                reasons=list(esc.reasons),
                recommendation=esc.proposal.get("recommendation"),
                proposal_card=offer_card(terms, profile) if terms else None,
                proposal_total=terms.total() if terms else None,
                answer=esc.answer,
                derived_from=esc.proposal.get("derived_from"),
                instruction=esc.proposal.get("instruction"),
                created_at=esc.created_at,
            )
        )
    return out


async def agreements(session: AsyncSession, creator_id: uuid.UUID) -> AgreementsOut:
    await creator_or_404(session, creator_id)
    profiles = Profiles(session, creator_id)
    rows = (
        await session.execute(
            select(Agreement, Conversation.brand_name)
            .join(Conversation, Conversation.id == Agreement.conversation_id)
            .where(Conversation.creator_id == creator_id)
            .order_by(Agreement.created_at.desc())
        )
    ).all()
    items: list[AgreementOut] = []
    total_closed = total_first = Decimal(0)
    comparable_n = 0
    for ag, brand in rows:
        final = Terms.model_validate(ag.terms)
        first_offer = await session.scalar(
            select(Offer)
            .where(Offer.conversation_id == ag.conversation_id, Offer.author == "brand")
            .order_by(Offer.created_at)
            .limit(1)
        )
        first_terms = Terms.model_validate(first_offer.terms) if first_offer else None
        comparable = bool(
            first_terms
            and ag.first_brand_offer
            and ag.first_brand_offer > 0
            and _scope(first_terms) == _scope(final)
        )
        if comparable:
            comparable_n += 1
            total_closed += ag.total
            total_first += ag.first_brand_offer
        items.append(
            AgreementOut(
                id=ag.id,
                conversation_id=ag.conversation_id,
                brand_name=brand,
                total=ag.total,
                first_brand_offer=ag.first_brand_offer,
                uplift=uplift_multiple(ag.first_brand_offer, ag.total),
                comparable=comparable,
                card=offer_card(final, await profiles.get(ag.profile_version)),
                created_at=ag.created_at,
            )
        )
    return AgreementsOut(
        items=items,
        aggregate=AgreementAggregate(
            count=len(items),
            comparable_count=comparable_n,
            total_closed=total_closed,
            total_first_offers=total_first,
            uplift=uplift_multiple(total_first, total_closed) if comparable_n else None,
        ),
    )


async def trace(session: AsyncSession, conversation_id: uuid.UUID) -> list[TraceEventOut]:
    await conversation_or_404(session, conversation_id)
    rows = (
        await session.scalars(
            select(AgentEvent)
            .where(AgentEvent.conversation_id == conversation_id)
            .order_by(AgentEvent.id)
        )
    ).all()
    return [
        TraceEventOut(
            id=r.id,
            run_id=r.run_id,
            kind=r.kind,
            name=r.name,
            input=r.input,
            output=r.output,
            error=r.error,
            model=r.model,
            tokens_in=r.tokens_in,
            tokens_out=r.tokens_out,
            duration_ms=r.duration_ms,
            started_at=r.started_at,
        )
        for r in rows
    ]


async def metrics(session: AsyncSession) -> MetricsOut:
    by_status = dict(
        (
            await session.execute(
                select(Conversation.status, func.count()).group_by(Conversation.status)
            )
        ).all()
    )

    async def n(*where) -> int:
        return (
            await session.scalar(select(func.count()).select_from(AgentEvent).where(*where))
        ) or 0

    node_ms = await session.scalar(
        select(func.avg(AgentEvent.duration_ms)).where(
            AgentEvent.kind == "node", AgentEvent.name == "reply"
        )
    )
    rejections = len(
        [
            1
            for (out,) in (
                await session.execute(select(AgentEvent.output).where(AgentEvent.kind == "commit"))
            ).all()
            if isinstance(out, dict) and out.get("ok") is False
        ]
    )
    guard_failed = len(
        [
            1
            for (out,) in (
                await session.execute(select(AgentEvent.output).where(AgentEvent.kind == "guard"))
            ).all()
            if isinstance(out, dict) and out.get("ok") is False
        ]
    )
    return MetricsOut(
        conversations_by_status=by_status,
        agreements=(await session.scalar(select(func.count()).select_from(Agreement))) or 0,
        escalations=(await session.scalar(select(func.count()).select_from(Escalation))) or 0,
        commit_rejections=rejections,
        safe_template_fallbacks=await n(AgentEvent.name == "used_safe_template"),
        guard_rewrites=guard_failed,
        llm_calls=await n(AgentEvent.kind == "llm"),
        tokens_in=(await session.scalar(select(func.coalesce(func.sum(AgentEvent.tokens_in), 0))))
        or 0,
        tokens_out=(await session.scalar(select(func.coalesce(func.sum(AgentEvent.tokens_out), 0))))
        or 0,
        avg_run_ms=int(node_ms) if node_ms else None,
    )
