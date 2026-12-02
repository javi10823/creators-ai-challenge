import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select

from app.agent.interpret import interpret_instruction
from app.api.auth import require_admin
from app.api.errors import ApiError
from app.api.tasks import ensure_running, runner_of
from app.db import SessionDep, session_scope
from app.models import Escalation, Message
from app.schemas import (
    AgreementsOut,
    AnswerRequest,
    EscalationOut,
    InterpretOut,
    InterpretRequest,
    Submitted,
)
from app.services import views
from app.services.inbox import get_input, submit_creator_answer

router = APIRouter(tags=["creator"], dependencies=[Depends(require_admin)])


@router.get("/api/creators/{creator_id}/escalations", response_model=list[EscalationOut])
async def list_escalations(
    creator_id: uuid.UUID, session: SessionDep, status: str | None = Query(default="pending")
) -> list[EscalationOut]:
    return await views.escalations(session, creator_id, None if status == "all" else status)


@router.post("/api/escalations/{escalation_id}/interpret", response_model=InterpretOut)
async def interpret(
    escalation_id: uuid.UUID, body: InterpretRequest, request: Request
) -> InterpretOut:
    """Free-text instruction ("offer them 1,000 if they add a story") -> exact terms the creator
    sees and confirms (by id) before anything is approved."""
    runner = runner_of(request.app)
    try:
        result = await interpret_instruction(runner.deps.llms, escalation_id, body.text)
    except ValueError as exc:
        raise ApiError(409, "already_answered", str(exc)) from exc
    return InterpretOut(
        understood=result["understood"],
        question=result.get("question"),
        escalation_id=uuid.UUID(result["escalation_id"]) if result.get("escalation_id") else None,
        summary=result.get("summary"),
        card=result.get("card"),
        needs_approval=result.get("needs_approval", []),
    )


@router.post("/api/escalations/{escalation_id}/answer", response_model=Submitted, status_code=202)
async def answer(escalation_id: uuid.UUID, body: AnswerRequest, request: Request) -> Submitted:
    runner_of(request.app)
    async with session_scope() as s:
        esc = await s.get(Escalation, escalation_id, populate_existing=True)
        if esc is None:
            raise ApiError(404, "not_found", "Unknown request.")
        input_id = body.input_id or uuid.uuid4()
        retry = await get_input(s, input_id) is not None  # a retry returns the stored input
        if esc.status != "pending" and not retry:
            raise ApiError(409, "already_answered", "This request was already answered.")
        if esc.kind == "post_close" and not (body.note or "").strip():
            raise ApiError(
                422, "note_required", "Write the reply for the brand: it is sent as you write it."
            )
        last = await s.scalar(
            select(func.coalesce(func.max(Message.seq), 0)).where(
                Message.conversation_id == esc.conversation_id
            )
        )
        inp = await submit_creator_answer(
            s,
            conversation_id=esc.conversation_id,
            escalation_id=escalation_id,
            decision=body.decision,
            note=body.note,
            input_id=input_id,
        )
        submitted = Submitted(
            conversation_id=esc.conversation_id, input_id=inp.id, after_seq=last or 0
        )
    await ensure_running(request.app, submitted.input_id)
    return submitted


@router.get("/api/creators/{creator_id}/agreements", response_model=AgreementsOut)
async def list_agreements(creator_id: uuid.UUID, session: SessionDep) -> AgreementsOut:
    return await views.agreements(session, creator_id)
