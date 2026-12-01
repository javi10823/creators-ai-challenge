"""Test setup. Needs a Postgres: run `scripts/test-db.sh` once (or set TEST_DATABASE_URL).

The schema is built by running the real Alembic migrations, so migrations are tested too.
"""

import os
import subprocess
import sys
from datetime import date

TEST_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://talent:talent@localhost:55871/talent_test"
)
os.environ["DATABASE_URL"] = TEST_URL  # must happen before `app` is imported
os.environ["TODAY_OVERRIDE"] = "2026-12-01"

import psycopg  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import session_scope  # noqa: E402
from app.seed import seed  # noqa: E402

TODAY = date(2026, 12, 1)


@pytest.fixture(scope="session", autouse=True)
def _schema() -> None:
    dsn = TEST_URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
        env=os.environ.copy(),
        cwd=os.path.dirname(os.path.dirname(__file__)),
    )


@pytest_asyncio.fixture(autouse=True)
async def _clean_and_seed(request):
    """Fresh, seeded data for every DB test. Pure-domain tests skip the database."""
    if "db" not in request.fixturenames:
        yield
        return
    async with session_scope() as s:
        names = (
            await s.execute(
                text(
                    "select tablename from pg_tables "
                    "where schemaname='public' and tablename <> 'alembic_version'"
                )
            )
        ).scalars()
        await s.execute(text(f"TRUNCATE {', '.join(names)} RESTART IDENTITY CASCADE"))
        await seed(s)
    yield


@pytest.fixture
def db() -> None:
    """Marker fixture: request it to get a clean seeded database."""
