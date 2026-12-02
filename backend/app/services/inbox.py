"""The durable inbox. Every brand message and creator answer is stored first, with an id
the client generated, then processed. Retrying the same id never duplicates anything."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Input, Message
from app.services.conversations import add_message, lock_conversation
from app.services.profile import FRESH, lock_creator


async def get_input(session: AsyncSession, input_id: uuid.UUID) -> Input | None:
    return await session.scalar(
        select(Input).where(Input.id == input_id).execution_options(**FRESH)
    )


class InputConflict(Exception):
    """A client-generated input id was reused for a different request."""


def _same_request(existing: Input, *, conversation_id: uuid.UUID | None, kind: str) -> None:
    if existing.kind != kind or (
        conversation_id is not None and existing.conversation_id != conversation_id
    ):
        raise InputConflict(str(existing.id))


async def start_conversation(
    session: AsyncSession, *, creator_id: uuid.UUID, brand_name: str, text: str, input_id: uuid.UUID
) -> tuple[Conversation, Input]:
    """Create a conversation and its first brand message (idempotent on input_id)."""
    existing = await get_input(session, input_id)
    if existing is not None:
        _same_request(existing, conversation_id=None, kind="brand_message")
        conv0 = await session.get(Conversation, existing.conversation_id)
        if (
            conv0 is None
            or conv0.creator_id != creator_id
            or conv0.brand_name != brand_name.strip()
            or existing.payload.get("text") != text
        ):
            raise InputConflict(str(existing.id))
        return conv0, existing
    # Lock order is creator first, BEFORE any insert: the new row's foreign key share-locks
    # the creator, and two such transactions then deadlock on the creator lock.
    await lock_creator(session, creator_id)
    conv = Conversation(creator_id=creator_id, brand_name=brand_name.strip(), status="new")
    session.add(conv)
    await session.flush()
    inp = Input(
        id=input_id,
        conversation_id=conv.id,
        kind="brand_message",
        payload={"text": text, "attempts": 0},
        status="pending",
    )
    session.add(inp)
    await add_message(session, conv.id, role="brand", content=text)
    await session.flush()
    return conv, inp


async def submit_brand_message(
    session: AsyncSession, *, conversation_id: uuid.UUID, text: str, input_id: uuid.UUID
) -> tuple[Input, Message | None]:
    existing = await get_input(session, input_id)
    if existing is not None:
        _same_request(existing, conversation_id=conversation_id, kind="brand_message")
        if existing.payload.get("text") != text:
            raise InputConflict(str(existing.id))
        return existing, None
    await lock_conversation(session, conversation_id)  # before the insert (see above)
    inp = Input(
        id=input_id,
        conversation_id=conversation_id,
        kind="brand_message",
        payload={"text": text, "attempts": 0},
        status="pending",
    )
    session.add(inp)
    msg = await add_message(session, conversation_id, role="brand", content=text)
    await session.flush()
    return inp, msg


async def submit_creator_answer(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    escalation_id: uuid.UUID,
    decision: str,
    note: str | None,
    input_id: uuid.UUID,
) -> Input:
    existing = await get_input(session, input_id)
    if existing is not None:
        _same_request(existing, conversation_id=conversation_id, kind="creator_answer")
        p = existing.payload
        if (p.get("escalation_id"), p.get("decision"), p.get("note")) != (
            str(escalation_id),
            decision,
            note,
        ):
            raise InputConflict(str(existing.id))
        return existing
    payload: dict[str, Any] = {
        "escalation_id": str(escalation_id),
        "decision": decision,
        "note": note,
        "attempts": 0,
    }
    inp = Input(
        id=input_id,
        conversation_id=conversation_id,
        kind="creator_answer",
        payload=payload,
        status="pending",
    )
    session.add(inp)
    await session.flush()
    return inp
