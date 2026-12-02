"""Escalations: the agent asking the creator to decide.

The escalation id is derived from the input that caused it, so replaying a crashed run
creates it once, not twice."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.policy import Violation
from app.domain.terms import Terms, terms_hash
from app.models import Escalation
from app.services.conversations import lock_conversation

_NS = uuid.UUID("6f1b6c1e-6b7a-4a52-9c52-3f0c7f1f0a11")


def escalation_id_for(input_id: uuid.UUID, kind: str) -> uuid.UUID:
    return uuid.uuid5(_NS, f"{input_id}:{kind}")


async def upsert_escalation(
    session: AsyncSession,
    *,
    escalation_id: uuid.UUID,
    conversation_id: uuid.UUID,
    kind: str,
    brand_quote: str,
    terms: Terms | None,
    reasons: list[dict[str, Any]],
    thread_id: str,
    extra: dict[str, Any] | None = None,
) -> Escalation:
    await lock_conversation(session, conversation_id)  # creator, then conversation, then this row
    existing = await session.get(Escalation, escalation_id, populate_existing=True)
    if existing is not None:
        return existing
    proposal: dict[str, Any] = {
        "terms": terms.model_dump(mode="json") if terms is not None else None,
        "thread_id": thread_id,
        **(extra or {}),
    }
    esc = Escalation(
        id=escalation_id,
        conversation_id=conversation_id,
        kind=kind,
        brand_quote=brand_quote,
        proposal=proposal,
        proposal_hash=terms_hash(terms) if terms is not None else None,
        reasons=reasons,
    )
    session.add(esc)
    await session.flush()
    return esc


def reasons_from(
    violations: list[Violation], extra_reason: str | None = None
) -> list[dict[str, Any]]:
    out = [{"code": v.code.value, "kind": v.kind.value, "message": v.message} for v in violations]
    if extra_reason:
        out.insert(0, {"code": "agent_reason", "kind": "info", "message": extra_reason})
    return out


async def mark_answered(
    session: AsyncSession, escalation_id: uuid.UUID, decision: dict[str, Any]
) -> None:
    esc = await session.get(Escalation, escalation_id)
    if esc is None:
        return
    await lock_conversation(session, esc.conversation_id)  # same order as everywhere else
    esc = await session.get(Escalation, escalation_id, populate_existing=True, with_for_update=True)
    if esc is not None and esc.status == "pending":
        esc.status = "answered"
        esc.answer = decision
        esc.answered_at = datetime.now(UTC)
        await session.flush()


async def get_escalation(session: AsyncSession, escalation_id: uuid.UUID) -> Escalation | None:
    return await session.get(Escalation, escalation_id, populate_existing=True)
