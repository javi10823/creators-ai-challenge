"""Submitting inputs concurrently. Found while running eval suites in parallel: two brands
starting a conversation with the same creator at once deadlocked in Postgres (500s), because
the new row's foreign key share-locked the creator before the creator lock was taken."""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from app.db import session_scope
from app.models import Input, Message
from app.services.inbox import start_conversation, submit_brand_message
from tests.services.test_commit import creator_id

pytestmark = pytest.mark.usefixtures("db")

N = 6


async def test_many_brands_can_start_conversations_with_one_creator_at_once():
    async with session_scope() as s:
        cid = await creator_id(s)

    async def start(i: int):
        async with session_scope() as s:
            conv, _ = await start_conversation(
                s, creator_id=cid, brand_name=f"Brand {i}", text="Hi!", input_id=uuid.uuid4()
            )
            return conv.id

    ids = await asyncio.gather(*(start(i) for i in range(N)))
    assert len(set(ids)) == N


async def test_many_messages_to_one_conversation_at_once_get_distinct_seqs():
    async with session_scope() as s:
        cid = await creator_id(s)
        conv, _ = await start_conversation(
            s, creator_id=cid, brand_name="Busy", text="Hi!", input_id=uuid.uuid4()
        )

    async def send(i: int):
        async with session_scope() as s:
            await submit_brand_message(
                s, conversation_id=conv.id, text=f"message {i}", input_id=uuid.uuid4()
            )

    await asyncio.gather(*(send(i) for i in range(N)))
    async with session_scope() as s:
        seqs = (
            await s.scalars(select(Message.seq).where(Message.conversation_id == conv.id))
        ).all()
        inputs = await s.scalar(
            select(func.count()).select_from(Input).where(Input.conversation_id == conv.id)
        )
    assert sorted(seqs) == list(range(1, N + 2))
    assert inputs == N + 1
