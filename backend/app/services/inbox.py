"""The durable inbox. Every brand message and creator answer is stored first, with an id
the client generated, then processed. Retrying the same id never duplicates anything."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Input, Message
from app.services.conversations import add_message
from app.services.profile import FRESH


async def get_input(session: AsyncSession, input_id: uuid.UUID) -> Input | None:
    return await session.scalar(
        select(Input).where(Input.id == input_id).execution_options(**FRESH)
    )


async def start_conversation(
    session: AsyncSession, *, creator_id: uuid.UUID, brand_name: str, text: str, input_id: uuid.UUID
) -> tuple[Conversation, Input]:
    """Create a conversation and its first brand message (idempotent on input_id)."""
    existing = await get_input(session, input_id)
    if existing is not None:
        return await session.get(Conversation, existing.conversation_id), existing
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
        return existing, None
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
