import uuid

import pytest_asyncio
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import select

from app.agent.graph import Deps
from app.agent.runner import AgentRunner
from app.agent.scripted import scripted
from app.config import get_settings
from app.db import make_checkpointer_pool, make_lock_pool, session_scope
from app.models import Creator
from app.services.inbox import start_conversation, submit_brand_message


@pytest_asyncio.fixture
async def make_runner(db):
    """Build a runner (its own Postgres pool and checkpointer). Call it twice to simulate a
    process restart: nothing survives except what is in the database."""
    pools = []

    async def make(llms=None):
        llms = llms or scripted()
        pool, lock_pool = make_checkpointer_pool(), make_lock_pool()
        await pool.open()
        await lock_pool.open()
        pools.extend([pool, lock_pool])
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        return AgentRunner(Deps(llms, get_settings()), saver, lock_pool), llms

    yield make
    for p in pools:
        await p.close()


class Talk:
    """Tiny helper to drive a conversation the way the API will."""

    def __init__(self, slug: str, brand: str):
        self.slug, self.brand = slug, brand
        self.conversation_id: uuid.UUID | None = None

    async def first(self, text: str) -> uuid.UUID:
        async with session_scope() as s:
            creator_id = await s.scalar(select(Creator.id).where(Creator.slug == self.slug))
            conv, inp = await start_conversation(
                s, creator_id=creator_id, brand_name=self.brand, text=text, input_id=uuid.uuid4()
            )
            self.conversation_id = conv.id
            return inp.id

    async def say(self, text: str) -> uuid.UUID:
        async with session_scope() as s:
            inp, _ = await submit_brand_message(
                s, conversation_id=self.conversation_id, text=text, input_id=uuid.uuid4()
            )
            return inp.id


@pytest_asyncio.fixture
def lucia():
    return Talk("lucia-ferraro", "Glow Skincare")
