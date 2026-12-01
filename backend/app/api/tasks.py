"""Background processing. The work belongs to the server, not to the browser tab: closing the
page, losing the connection or restarting the client never cancels or duplicates a run."""

import asyncio
import logging
import uuid

from fastapi import FastAPI

from app.api.errors import ApiError
from app.db import session_scope
from app.models import Input
from app.services.inbox import get_input

log = logging.getLogger("api.tasks")


def runner_of(app: FastAPI):
    runner = getattr(app.state, "runner", None)
    if runner is None:
        raise ApiError(
            503,
            "llm_not_configured",
            "The agent is not configured on this server (missing ANTHROPIC_API_KEY).",
        )
    return runner


async def ensure_running(app: FastAPI, input_id: uuid.UUID) -> None:
    """Start processing an input unless it is finished or already being processed here."""
    runner = runner_of(app)
    async with session_scope() as s:
        inp: Input | None = await get_input(s, input_id)
    if inp is None:
        raise ApiError(404, "not_found", "Unknown input.")
    if inp.status in ("applied", "failed"):
        return
    tasks: dict[uuid.UUID, asyncio.Task] = app.state.tasks
    existing = tasks.get(input_id)
    if existing is not None and not existing.done():
        return

    async def run() -> None:
        try:
            await runner.process(input_id)
        except Exception:
            log.exception("input %s failed", input_id)  # already recorded on the input

    task = asyncio.create_task(run())
    tasks[input_id] = task
    task.add_done_callback(lambda t: tasks.pop(input_id, None))
