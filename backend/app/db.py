"""Database resources.

Two separate resources on purpose (see DECISIONS): the domain uses a SQLAlchemy async
engine; the LangGraph checkpointer uses its own psycopg pool. A SQLAlchemy commit does
NOT include a checkpoint write, and nothing in the design assumes it does.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

_settings = get_settings()

engine = create_async_engine(_settings.database_url, pool_size=10, pool_pre_ping=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """One short transaction. Commits on success, rolls back on error."""
    async with SessionFactory() as session, session.begin():
        yield session


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency."""
    async with SessionFactory() as session, session.begin():
        yield session


def make_checkpointer_pool() -> AsyncConnectionPool:
    # autocommit + dict_row are required by AsyncPostgresSaver.
    return AsyncConnectionPool(
        _settings.psycopg_dsn,
        min_size=1,
        max_size=5,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row},
    )


SessionDep = Annotated[AsyncSession, Depends(get_session)]
