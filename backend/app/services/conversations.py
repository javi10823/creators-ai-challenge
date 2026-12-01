import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Message
from app.services.profile import FRESH, lock_creator

TERMINAL_STATUSES = {"closed", "declined", "lost", "spam"}


async def lock_conversation(session: AsyncSession, conversation_id: uuid.UUID) -> Conversation:
    """Take the creator lock, then the conversation lock (the one allowed order), and return
    the conversation freshly read."""
    creator_id = await session.scalar(
        select(Conversation.creator_id).where(Conversation.id == conversation_id)
    )
    if creator_id is None:
        raise LookupError(f"conversation {conversation_id} not found")
    await lock_creator(session, creator_id)
    return await session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .with_for_update()
        .execution_options(**FRESH)
    )


async def add_message(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    *,
    role: str,
    content: str,
    kind: str = "text",
    offer_id: uuid.UUID | None = None,
    intent: str | None = None,
    refers_offer_id: uuid.UUID | None = None,
) -> Message:
    """Append a message with the next seq. Takes the locks (re-entrant within one
    transaction), so seq values are gapless and unique."""
    await lock_conversation(session, conversation_id)
    seq = await session.scalar(
        select(func.coalesce(func.max(Message.seq), 0) + 1).where(
            Message.conversation_id == conversation_id
        )
    )
    msg = Message(
        conversation_id=conversation_id,
        seq=seq,
        role=role,
        kind=kind,
        content=content,
        offer_id=offer_id,
        intent=intent,
        refers_offer_id=refers_offer_id,
    )
    session.add(msg)
    await session.flush()
    return msg
