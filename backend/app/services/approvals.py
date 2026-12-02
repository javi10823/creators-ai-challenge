"""The ONLY place an Approval is created. It is called from the creator's answer endpoint,
never from the agent. An approval covers one exact set of terms (by hash), and those terms
come from the escalation the creator was shown, not from the caller."""

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.authorize import ApprovalView, approvable
from app.domain.policy import Kind, evaluate
from app.domain.terms import Terms, terms_hash
from app.models import Approval, Escalation
from app.services.conversations import lock_conversation
from app.services.profile import FRESH, get_current_profile, load_commitments


class ApprovalError(ValueError):
    """The approval request does not match the escalation the creator saw."""


async def _lock_escalation(session: AsyncSession, escalation_id: uuid.UUID) -> Escalation:
    """Locks in the global order: creator, conversation, then the escalation row."""
    conversation_id = await session.scalar(
        select(Escalation.conversation_id).where(Escalation.id == escalation_id)
    )
    if conversation_id is None:
        raise ApprovalError("escalation not found")
    await lock_conversation(session, conversation_id)
    return await session.scalar(
        select(Escalation)
        .where(Escalation.id == escalation_id)
        .with_for_update()
        .execution_options(**FRESH)
    )


async def grant_approval(
    session: AsyncSession, *, escalation_id: uuid.UUID, today: date
) -> Approval:
    """The creator approved the proposal of this escalation, exactly as stored.

    Terms and hash are read from the escalation; `covers` is computed here from the current
    evaluation, so an approval can only cover violations that existed when the creator looked.
    """
    esc = await _lock_escalation(session, escalation_id)
    if esc.kind != "approval" or esc.status != "pending":
        raise ApprovalError("escalation is not a pending approval request")
    raw = esc.proposal.get("terms")
    if raw is None:
        raise ApprovalError("escalation has no proposed terms")
    terms = Terms.model_validate(raw)
    h = terms_hash(terms)
    if esc.proposal_hash != h:
        raise ApprovalError("escalation proposal does not match its hash")

    from app.models import Conversation

    conv = await session.get(Conversation, esc.conversation_id)
    version, profile = await get_current_profile(session, conv.creator_id)
    commitments = await load_commitments(session, conv.creator_id)
    if not approvable(terms, profile, commitments, today):
        raise ApprovalError(
            "the proposal is blocked or incomplete: there is nothing exact to approve"
        )
    ev = evaluate(terms, profile, commitments, today)
    needed = {v.code.value for v in ev.violations if v.kind == Kind.NEEDS_APPROVAL}
    shown = {r.get("code") for r in (esc.reasons or []) if isinstance(r, dict)}
    if shown and needed - shown:
        # The rules changed after the creator was shown this request: today these terms need
        # approval for something she never saw. Do not cover it; ask again.
        raise ApprovalError(
            "the rules changed since this request was shown; the creator has not seen: "
            + ", ".join(sorted(needed - shown))
        )
    seen_version = esc.proposal.get("profile_version")
    if seen_version is not None and seen_version != version:
        # The profile was edited after the creator was shown this request. Even when the same
        # codes still apply, their numbers (a floor, a limit) may differ from what she read.
        shown_pairs = {(r.get("code"), r.get("message")) for r in (esc.reasons or [])}
        now_pairs = {
            (v.code.value, v.message) for v in ev.violations if v.kind == Kind.NEEDS_APPROVAL
        }
        if now_pairs - shown_pairs:
            raise ApprovalError(
                "the creator's rules were edited after this request was shown; "
                "it needs a fresh look before it can be approved"
            )
    covers = sorted(needed)
    approval = Approval(
        creator_id=conv.creator_id,
        conversation_id=esc.conversation_id,
        escalation_id=esc.id,
        terms_hash=h,
        covers=covers,
    )
    session.add(approval)
    esc.status = "answered"
    esc.answer = {"decision": "approve"}
    esc.answered_at = datetime.now(UTC)
    await session.flush()
    return approval


async def reject_escalation(session: AsyncSession, *, escalation_id: uuid.UUID) -> None:
    """The creator said no. Closes the escalation and voids any approval tied to it."""
    esc = await _lock_escalation(session, escalation_id)
    if esc.status != "pending":
        raise ApprovalError("escalation was already answered")
    esc.status = "answered"
    esc.answer = {"decision": "reject"}
    esc.answered_at = datetime.now(UTC)
    await session.execute(
        update(Approval)
        .where(Approval.escalation_id == esc.id, Approval.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await session.flush()


async def load_approvals(session: AsyncSession, conversation_id: uuid.UUID) -> list[ApprovalView]:
    rows = (
        await session.scalars(
            select(Approval)
            .where(Approval.conversation_id == conversation_id)
            .execution_options(**FRESH)
        )
    ).all()
    return [
        ApprovalView(a.id, a.terms_hash, list(a.covers), a.revoked_at is not None) for a in rows
    ]
