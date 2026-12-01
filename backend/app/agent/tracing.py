"""Agent observability (PLAN section 4.2).

Every node, LLM call, tool call, decision, guard verdict and commit result becomes an
`agent_events` row. Events are written in their OWN transaction, so a rejected commit (which
rolls back the domain write) still leaves its trace, and a tracing failure never breaks a
negotiation.
"""

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from app.db import SessionFactory
from app.models import AgentEvent

log = logging.getLogger("agent.trace")

MAX_CHARS = 6000
SECRET_KEY = re.compile(r"(api[_-]?key|secret|token|password|authorization|credential)", re.I)


def jsonable(obj: Any, depth: int = 0) -> Any:
    """Make anything JSON-safe, redact secrets, and clip big payloads."""
    if depth > 8:
        return "…"
    if obj is None or isinstance(obj, bool | int | float):
        return obj
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, uuid.UUID | date | datetime):
        return str(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, str):
        return obj if len(obj) <= MAX_CHARS else obj[:MAX_CHARS] + f"…[+{len(obj) - MAX_CHARS}]"
    if isinstance(obj, dict):
        return {
            str(k): ("[redacted]" if SECRET_KEY.search(str(k)) else jsonable(v, depth + 1))
            for k, v in obj.items()
        }
    if isinstance(obj, list | tuple | set | frozenset):
        return [jsonable(v, depth + 1) for v in list(obj)[:60]]
    if hasattr(obj, "model_dump"):
        return jsonable(obj.model_dump(mode="json"), depth + 1)
    if hasattr(obj, "__dataclass_fields__"):
        return jsonable({k: getattr(obj, k) for k in obj.__dataclass_fields__}, depth + 1)
    return str(obj)[:500]


@dataclass
class Span:
    output: Any = None
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Tracer:
    conversation_id: uuid.UUID
    run_id: uuid.UUID
    input_id: uuid.UUID | None = None

    async def emit(
        self,
        kind: str,
        name: str,
        *,
        input: Any = None,
        output: Any = None,
        error: str | None = None,
        model: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        duration_ms: int | None = None,
    ) -> None:
        try:
            async with SessionFactory() as s, s.begin():
                s.add(
                    AgentEvent(
                        run_id=self.run_id,
                        conversation_id=self.conversation_id,
                        input_id=self.input_id,
                        kind=kind,
                        name=name,
                        input=jsonable(input) if input is not None else None,
                        output=jsonable(output) if output is not None else None,
                        error=error[:2000] if error else None,
                        model=model,
                        tokens_in=tokens_in,
                        tokens_out=tokens_out,
                        duration_ms=duration_ms,
                    )
                )
        except Exception:  # tracing must never break the agent
            log.exception("could not write agent event %s/%s", kind, name)

    @asynccontextmanager
    async def span(self, kind: str, name: str, input: Any = None) -> AsyncIterator[Span]:
        sp = Span()
        t0 = time.perf_counter()
        try:
            yield sp
        except BaseException as exc:
            await self.emit(
                kind,
                name,
                input=input,
                output=sp.output,
                error=f"{type(exc).__name__}: {exc}",
                model=sp.model,
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )
            raise
        else:
            await self.emit(
                kind,
                name,
                input=input,
                output=sp.output,
                model=sp.model,
                tokens_in=sp.tokens_in,
                tokens_out=sp.tokens_out,
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )
