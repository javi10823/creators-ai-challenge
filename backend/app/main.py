import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.agent.graph import Deps
from app.agent.llm import build_llms
from app.agent.runner import AgentRunner
from app.api import auth, conversations, creators, errors, escalations, inspector
from app.config import get_settings
from app.db import make_checkpointer_pool, make_lock_pool

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


async def _reconcile_loop(runner: AgentRunner) -> None:
    """Pick up inputs a dead process (or a bad minute at the provider) left unfinished."""
    while True:
        await asyncio.sleep(30)
        try:
            await runner.reconcile(older_than_seconds=30)
        except Exception:
            log.exception("reconcile pass failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    pool, lock_pool = make_checkpointer_pool(), make_lock_pool()
    await pool.open()
    await lock_pool.open()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()  # creates the checkpoint tables; Alembic does not manage them
    app.state.tasks = {}
    app.state.runner = None
    background: list[asyncio.Task] = []
    if settings.anthropic_api_key:
        runner = AgentRunner(Deps(build_llms(settings), settings), saver, lock_pool)
        app.state.runner = runner
        background.append(asyncio.create_task(_reconcile_loop(runner)))
    else:
        log.warning(
            "ANTHROPIC_API_KEY is not set: the agent is disabled (the rest of the API works)."
        )
    if settings.auth_password == "change-me" or settings.session_secret.startswith("dev-only"):
        if not settings.allow_insecure_defaults:
            # A default session secret means anyone can forge an admin cookie, and the admin
            # can approve below-floor deals: refuse to serve rather than warn.
            raise RuntimeError(
                "Refusing to start with the default AUTH_PASSWORD / SESSION_SECRET. Set real "
                "values, or ALLOW_INSECURE_DEFAULTS=true for local development."
            )
        log.warning("Default demo credentials in use (ALLOW_INSECURE_DEFAULTS is on).")
    try:
        yield
    finally:
        for t in [*background, *app.state.tasks.values()]:
            t.cancel()
        await pool.close()
        await lock_pool.close()


def create_app(*, with_lifespan: bool = True) -> FastAPI:
    app = FastAPI(title="AI Talent Agent", lifespan=lifespan if with_lifespan else None)
    errors.install(app)
    app.state.tasks = {}
    app.state.runner = None
    for module in (auth, creators, conversations, escalations, inspector):
        app.include_router(module.router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    if STATIC_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            # Unknown /api/* must stay a 404, not the SPA shell.
            if path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            file = (STATIC_DIR / path).resolve()
            if path and file.is_file() and STATIC_DIR.resolve() in file.parents:
                return FileResponse(file)
            return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
