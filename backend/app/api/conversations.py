import asyncio
import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from app.api.auth import require_admin, require_auth
from app.api.errors import ApiError
from app.api.tasks import ensure_running, runner_of
from app.config import get_settings
from app.db import SessionDep, session_scope
from app.models import AgentEvent, Input, Message
from app.schemas import (
    ConversationCreate,
    ConversationOut,
    InboxOut,
    MessageCreate,
    MessageOut,
    Submitted,
)
from app.services import views
from app.services.deal_sheet import public_sheet
from app.services.inbox import get_input, start_conversation, submit_brand_message

router = APIRouter(tags=["conversations"], dependencies=[Depends(require_auth)])

# What the "Thinking" indicator says while the agent works. Only steps the brand may see.
LABELS = {
    ("node", "understand"): "Reading your message",
    ("tool", "get_creator_profile"): "Checking the rates",
    ("tool", "price_terms"): "Pricing the scope",
    ("tool", "check_terms"): "Checking the terms",
    ("tool", "propose_terms"): "Putting the offer together",
    ("tool", "ask_brand"): "Preparing a question",
    ("tool", "escalate_to_creator"): "Checking with the creator",
    ("node", "negotiate"): "Working out the best move",
    ("llm", "write_reply"): "Writing the reply",
    ("guard", "guard"): "Double-checking the reply",
    ("commit", "commit_offer"): "Recording the offer",
    ("commit", "commit_agreement"): "Recording the agreement",
}
POLL_SECONDS = 0.4
MAX_STREAM_SECONDS = 150


async def _check_rate_limit() -> None:
    limit = get_settings().max_messages_per_hour
    since = datetime.now(UTC) - timedelta(hours=1)
    async with session_scope() as s:
        n = await s.scalar(
            select(func.count())
            .select_from(Input)
            .where(Input.kind == "brand_message", Input.created_at > since)
        )
    if (n or 0) >= limit:
        raise ApiError(
            429, "rate_limited", "The demo reached its hourly message limit. Try again later."
        )


@router.post("/api/conversations", response_model=Submitted, status_code=201)
async def create_conversation(body: ConversationCreate, request: Request) -> Submitted:
    runner_of(request.app)
    await _check_rate_limit()
    async with session_scope() as s:
        await views.creator_or_404(s, body.creator_id)
        conv, inp = await start_conversation(
            s,
            creator_id=body.creator_id,
            brand_name=body.brand_name,
            text=body.text,
            input_id=body.input_id or uuid.uuid4(),
        )
        submitted = Submitted(conversation_id=conv.id, input_id=inp.id, after_seq=0)
    await ensure_running(request.app, submitted.input_id)
    return submitted


@router.post(
    "/api/conversations/{conversation_id}/messages", response_model=Submitted, status_code=202
)
async def send_message(
    conversation_id: uuid.UUID, body: MessageCreate, request: Request
) -> Submitted:
    runner_of(request.app)
    await _check_rate_limit()
    async with session_scope() as s:
        await views.conversation_or_404(s, conversation_id)
        before = await s.scalar(
            select(func.coalesce(func.max(Message.seq), 0)).where(
                Message.conversation_id == conversation_id
            )
        )
        inp, _ = await submit_brand_message(
            s,
            conversation_id=conversation_id,
            text=body.text,
            input_id=body.input_id or uuid.uuid4(),
        )
    await ensure_running(request.app, inp.id)
    return Submitted(conversation_id=conversation_id, input_id=inp.id, after_seq=before or 0)


@router.get("/api/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(conversation_id: uuid.UUID, session: SessionDep) -> ConversationOut:
    return await views.conversation_detail(session, conversation_id)


@router.get(
    "/api/creators/{creator_id}/inbox",
    response_model=InboxOut,
    dependencies=[Depends(require_admin)],
)
async def get_inbox(creator_id: uuid.UUID, session: SessionDep) -> InboxOut:
    return await views.inbox(session, creator_id)


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?¡¿])\s+", text.strip())
    return [p for p in parts if p]


@router.get("/api/inputs/{input_id}/stream")
async def stream_input(
    input_id: uuid.UUID, request: Request, after_seq: int = 0
) -> StreamingResponse:
    """Server-sent events for one input: progress steps, the (already validated) reply in
    pieces, the structured deal sheet, then done/error.

    The agent keeps working if the client disconnects, and a client that reconnects with the
    same `after_seq` gets everything it missed: the state lives in the database."""
    async with session_scope() as s:
        inp = await get_input(s, input_id)
    if inp is None:
        raise ApiError(404, "not_found", "Unknown input.")
    conversation_id = inp.conversation_id
    await ensure_running(request.app, input_id)

    async def events():
        cursor, sent_seq, label, sheet_seen = 0, after_seq, None, None
        started = last_ping = time.monotonic()
        yield _sse("status", {"label": "Thinking…"})
        while True:
            if await request.is_disconnected():
                return
            async with session_scope() as s:
                current = await get_input(s, input_id)  # read the status BEFORE the rest
                evs = (
                    await s.scalars(
                        select(AgentEvent)
                        .where(
                            AgentEvent.conversation_id == conversation_id,
                            AgentEvent.input_id == input_id,
                            AgentEvent.id > cursor,
                        )
                        .order_by(AgentEvent.id)
                    )
                ).all()
                msgs = (
                    await s.scalars(
                        select(Message)
                        .where(
                            Message.conversation_id == conversation_id,
                            Message.role == "agent",
                            Message.seq > sent_seq,
                        )
                        .order_by(Message.seq)
                    )
                ).all()
                detail = await views.conversation_detail(s, conversation_id) if msgs else None
                sheet = await public_sheet(s, conversation_id)
            for ev in evs:
                cursor = ev.id
                text = LABELS.get((ev.kind, ev.name))
                if text and text != label:
                    label = text
                    yield _sse("status", {"label": text})
            for m in msgs:
                sent_seq = m.seq
                out: MessageOut = next(x for x in detail.messages if x.seq == m.seq)
                for piece in _sentences(m.content):
                    yield _sse("message_delta", {"seq": m.seq, "text": piece + " "})
                    await asyncio.sleep(0.08)
                yield _sse("message", out.model_dump(mode="json"))
            sig = json.dumps(sheet, sort_keys=True, default=str)
            if sig != sheet_seen:
                sheet_seen = sig
                yield _sse("deal_sheet", sheet)
            if current.status == "applied":
                yield _sse("done", {"result": current.result})
                return
            if current.status == "failed":
                yield _sse(
                    "agent_error",  # not "error": EventSource uses that name for network errors
                    {
                        "code": "agent_failed",
                        "message": "The agent could not process this message. Please try again.",
                    },
                )
                return
            now = time.monotonic()
            if now - started > MAX_STREAM_SECONDS:
                yield _sse("timeout", {"message": "Still working; reconnect to keep following."})
                return
            if now - last_ping > 15:
                last_ping = now
                yield ": ping\n\n"
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
