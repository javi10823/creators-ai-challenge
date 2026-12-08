"""Runs inputs through the graph, one conversation at a time, surviving restarts.

* Inputs are durable rows; `process` is safe to call again for the same input.
* One conversation is processed by one process at a time (Postgres advisory lock).
* A brand message gets its own LangGraph thread. If the run escalates it stops at
  `interrupt()`; the thread id is stored on the escalation, so the creator's answer
  (another request, maybe another process, maybe after a restart) resumes THAT thread
  from the Postgres checkpoint.
"""

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import func, select

from app.agent import templates
from app.agent.graph import Deps, build_graph
from app.agent.tracing import Tracer
from app.db import session_scope
from app.models import Conversation, Creator, Escalation, Input, Message
from app.services.approvals import ApprovalError
from app.services.conversations import add_message
from app.services.escalations import get_escalation
from app.services.inbox import get_input

log = logging.getLogger("agent.runner")


def _lock_key(conversation_id: uuid.UUID) -> int:
    return int.from_bytes(conversation_id.bytes[:8], "big", signed=True)


class AgentRunner:
    def __init__(
        self, deps: Deps, checkpointer: BaseCheckpointSaver, lock_pool: AsyncConnectionPool
    ):
        self.deps = deps
        self.graph = build_graph(deps, checkpointer)
        self.lock_pool = lock_pool

    @asynccontextmanager
    async def _conversation_lock(self, conversation_id: uuid.UUID):
        async with self.lock_pool.connection() as conn:
            await conn.execute("select pg_advisory_lock(%s)", (_lock_key(conversation_id),))
            try:
                yield
            finally:
                await conn.execute("select pg_advisory_unlock(%s)", (_lock_key(conversation_id),))

    # ---------------------------------------------------------------------------------
    async def process(self, input_id: uuid.UUID) -> dict[str, Any]:
        async with session_scope() as s:
            inp = await get_input(s, input_id)
            if inp is None:
                raise LookupError(f"input {input_id} not found")
            conversation_id = inp.conversation_id
        async with self._conversation_lock(conversation_id):
            async with session_scope() as s:
                inp = await get_input(s, input_id)
                if inp.status == "applied":
                    return inp.result or {}
                payload = dict(inp.payload)
                payload["attempts"] = int(payload.get("attempts", 0)) + 1
                inp.payload = payload
                inp.status = "processing"
                kind = inp.kind
            try:
                if kind == "brand_message":
                    result = await self._brand(input_id, conversation_id, payload["attempts"])
                else:
                    result = await self._creator_answer(input_id, conversation_id, payload)
            except Exception as exc:
                log.exception("input %s failed", input_id)
                async with session_scope() as s:
                    inp = await get_input(s, input_id)
                    inp.status = "failed"
                    inp.result = {"error": f"{type(exc).__name__}: {exc}"[:500]}
                await Tracer(conversation_id, uuid.uuid4(), input_id).emit(
                    "node", "run_failed", error=f"{type(exc).__name__}: {exc}"
                )
                raise
            async with session_scope() as s:
                inp = await get_input(s, input_id)
                inp.status = "applied"
                inp.result = result
            return result

    # ---------------------------------------------------------------------------------
    async def _brand(
        self, input_id: uuid.UUID, conversation_id: uuid.UUID, attempt: int
    ) -> dict[str, Any]:
        async with session_scope() as s:
            conv = await s.get(Conversation, conversation_id, populate_existing=True)
            creator = await s.get(Creator, conv.creator_id)
            pending = await s.scalar(
                select(Escalation)
                .where(
                    Escalation.conversation_id == conversation_id, Escalation.status == "pending"
                )
                .limit(1)
            )
            waiting = pending is not None
            first = creator.name.split()[0]
            lang = ((pending.proposal or {}).get("language") if pending else None) or "en"
            waits = 0
            if pending is not None:
                waits = (
                    await s.scalar(
                        select(func.count())
                        .select_from(Message)
                        .where(
                            Message.conversation_id == conversation_id,
                            Message.kind == "wait",
                            Message.created_at >= pending.created_at,
                        )
                    )
                    or 0
                )
        if waiting:
            # The creator has not answered yet: keep the message and leave the paused run alone;
            # it is picked up when the run resumes. Reassure the brand in its own language, but
            # at most twice per escalation (the first goes out with the escalation itself), so a
            # pushy brand does not get a thread of identical robot replies.
            if waits < 2:
                async with session_scope() as s:
                    await add_message(
                        s,
                        conversation_id,
                        role="agent",
                        kind="wait",
                        content=templates.render(
                            "wait" if waits == 0 else "wait_more", lang, first=first
                        ),
                    )
            return {"queued_until_creator_answers": True}

        thread_id = f"{conversation_id}:{input_id}:{attempt}"
        state = {
            "conversation_id": str(conversation_id),
            "input_id": str(input_id),
            "run_id": str(uuid.uuid4()),
            "thread_id": thread_id,
        }
        config = {"configurable": {"thread_id": thread_id}}
        await self.graph.ainvoke(state, config)
        return await self._outcome(config, thread_id)

    async def _outcome(self, config: dict[str, Any], thread_id: str) -> dict[str, Any]:
        snap = await self.graph.aget_state(config)
        if snap.next:
            return {"awaiting_creator": snap.values.get("escalation_id"), "thread_id": thread_id}
        return snap.values.get("result") or {"done": True}

    async def _creator_answer(
        self, input_id: uuid.UUID, conversation_id: uuid.UUID, payload: dict[str, Any]
    ) -> dict[str, Any]:
        async with session_scope() as s:
            esc = await get_escalation(s, uuid.UUID(payload["escalation_id"]))
            if esc is None or esc.conversation_id != conversation_id:
                raise ApprovalError("escalation not found for this conversation")
            thread_id = esc.proposal["thread_id"]
        config = {"configurable": {"thread_id": thread_id}}
        answer = {k: payload[k] for k in ("escalation_id", "decision", "note")}
        answer["input_id"] = str(input_id)
        for _ in range(3):
            snap = await self.graph.aget_state(config)
            if not snap.next:
                break
            if any(t.interrupts for t in snap.tasks):
                # Validate BEFORE resuming: an answer the graph cannot apply would leave the
                # thread frozen on it. Refuse it here and leave the thread untouched.
                self._validate_answer(esc, payload)
                await self.graph.ainvoke(Command(resume=answer), config)
                break
            # A previous process died after the interrupt was answered or before the
            # checkpoint of the last step: continue from the checkpoint, then look again.
            await self.graph.ainvoke(None, config)
        return await self._outcome(config, thread_id)

    @staticmethod
    def _validate_answer(esc, payload: dict[str, Any]) -> None:
        if payload["decision"] not in ("approve", "reject"):
            raise ApprovalError("decision must be 'approve' or 'reject'")
        # Answered with the SAME decision: a process died after the domain write (approval or
        # rejection) but before the checkpoint moved past the interrupt. Resume; apply_answer
        # is idempotent. A different decision on an answered request is still refused.
        if esc.status != "pending" and (esc.answer or {}).get("decision") != payload["decision"]:
            raise ApprovalError("this escalation was already answered")
        if esc.kind == "post_close" and not (payload.get("note") or "").strip():
            raise ApprovalError("a reply to the brand is needed (it is sent as written)")

    # ---------------------------------------------------------------------------------
    async def reconcile(self, older_than_seconds: int = 30) -> list[uuid.UUID]:
        """Retry inputs a dead process left half-done."""
        cutoff = datetime.now(UTC) - timedelta(seconds=older_than_seconds)
        async with session_scope() as s:
            rows = (
                await s.execute(
                    select(Input.id, Input.status, Input.payload).where(
                        Input.status.in_(["pending", "processing", "failed"]),
                        Input.created_at < cutoff,
                    )
                )
            ).all()
        # a failed input is retried a few times (providers have bad minutes), then left alone
        ids = [r.id for r in rows if r.status != "failed" or int(r.payload.get("attempts", 0)) < 3]
        done: list[uuid.UUID] = []
        for input_id in ids:
            try:
                await self.process(input_id)
                done.append(input_id)
            except Exception:
                log.exception("reconcile: input %s still failing", input_id)
        return done
