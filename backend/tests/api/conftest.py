import asyncio
import json

import httpx
import pytest_asyncio

from app.api import auth
from app.main import create_app
from tests.agent.conftest import make_runner  # noqa: F401  (fixture reused)


@pytest_asyncio.fixture
async def api(make_runner):  # noqa: F811
    """A logged-in client talking to the real app (routers, auth, SSE) with a scripted model."""
    auth._attempts.clear()
    runner, llms = await make_runner()
    app = create_app(with_lifespan=False)
    app.state.runner = runner
    transport = httpx.ASGITransport(app=app, client=("203.0.113.9", 4000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post("/api/auth/login", json={"username": "demo", "password": "change-me"})
        assert r.status_code == 200
        client.llms, client.app_ = llms, app
        yield client
        # a test may start work it never waits for: let it finish before the pools close
        pending = list(app.state.tasks.values())
        if pending:
            await asyncio.wait(pending, timeout=15)


def parse_sse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.split("\n\n"):
        event, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event:
            out.append((event, data))
    return out
