"""Asking the creator: store the escalation, pause, and apply her answer.

    post_close -> prepare_escalation -> await_creator (interrupt) -> apply_answer
    apply_answer -> reply | understand | negotiate

`await_creator` only calls `interrupt()`: LangGraph re-runs a node from its first line when
it resumes, so no side effect may sit before the interrupt.
"""

import uuid
from typing import Any

from langgraph.types import interrupt

from app.agent import templates
from app.agent.context import Ctx, load_ctx
from app.agent.nodes.common import conversation_id, finish, last_brand_words, proposal_for
from app.agent.state import Deps, State
from app.agent.tracing import Tracer
from app.db import session_scope
from app.domain.authorize import approvable
from app.domain.policy import evaluate
from app.domain.terms import Terms
from app.models import Escalation
from app.services.approvals import ApprovalError, grant_approval, reject_escalation
from app.services.conversations import add_message
from app.services.escalations import (
    escalation_id_for,
    get_escalation,
    mark_answered,
    reasons_from,
    upsert_escalation,
)


async def prepare_escalation(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    cid = conversation_id(state)
    action = state["action"] or {}
    input_id = uuid.UUID(state["input_id"])
    kind = "post_close" if state.get("route") == "post_close_escalation" else "approval"
    n = int(state.get("esc_n") or 0) + 1  # a replay reuses n; a new escalation gets n+1
    terms = Terms.model_validate(action["proposal"]) if action.get("proposal") else None
    language = state.get("language", "en")
    async with session_scope() as s:
        ctx = await load_ctx(s, cid)
        if terms is not None and proposal_for(terms, ctx) is None:
            terms = None
        violations = (
            evaluate(terms, ctx.profile, ctx.commitments, ctx.today).violations if terms else []
        )
        esc = await upsert_escalation(
            s,
            escalation_id=escalation_id_for(input_id, f"{kind}-{n}"),
            conversation_id=cid,
            kind=kind,
            brand_quote=action.get("brand_quote", ""),
            terms=terms,
            reasons=reasons_from(violations, action.get("reason")),
            thread_id=state["thread_id"],
            extra={
                "recommendation": action.get("recommendation"),
                "request": action.get("request"),
                "language": language,
                "profile_version": ctx.profile_version,
            },
        )
        text = templates.render(
            "post_close" if kind == "post_close" else "wait",
            language,
            first=ctx.creator_first_name,
        )
        # A replay of this node must not post the holding message twice, so look for it
        # AFTER the brand message being answered. (Comparing with last_processed_seq was
        # wrong: after a resumed run that marker can sit before an older holding message,
        # and the brand then got no reply at all to a second escalation.)
        answering = state.get("upto_seq") or ctx.last_processed_seq
        already = any(
            m.role == "agent" and m.content == text and m.seq > answering for m in ctx.messages
        )
        if not already:
            await add_message(s, cid, role="agent", content=text, kind="wait")
        await finish(
            s,
            cid,
            state.get("upto_seq"),
            status=None if kind == "post_close" else "awaiting_creator",
        )
    await tr.emit(
        "decision", "escalated", output={"escalation_id": str(esc.id), "reasons": esc.reasons}
    )
    return {"escalation_id": str(esc.id), "escalation_kind": kind, "route": "await", "esc_n": n}


async def post_close(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    async with session_scope() as s:
        ctx = await load_ctx(s, conversation_id(state))
    request = last_brand_words(ctx)
    action = {
        "type": "escalate",
        "reason": "The brand wrote after the deal was closed.",
        "recommendation": "The agreement stays as recorded; tell me what to answer.",
        "brand_quote": request,
        "proposal": None,
        "request": request,
    }
    return {"action": action, "route": "post_close_escalation"}


async def await_creator(state: State) -> dict[str, Any]:
    # Nothing with side effects before the interrupt: this node restarts on resume.
    answer = interrupt(
        {"escalation_id": state["escalation_id"], "kind": state.get("escalation_kind")}
    )
    return {"answer": answer}


# ---- the creator's answer ------------------------------------------------------------------
async def apply_answer(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    ans = state["answer"] or {}
    fresh: dict[str, Any] = {"run_id": str(uuid.uuid4())}  # the Inspector shows a new run
    if ans.get("input_id"):
        fresh["input_id"] = ans["input_id"]
    esc_id = uuid.UUID(ans["escalation_id"])
    async with session_scope() as s:
        ctx = await load_ctx(s, conversation_id(state))
        esc = await get_escalation(s, esc_id)
    if esc is None:
        raise ApprovalError("escalation not found")

    approve = ans.get("decision") == "approve"
    note = ans.get("note") or ""
    if esc.kind == "post_close":
        out = await _relay_post_close(esc, ans.get("decision"), approve, note)
    elif not approve:
        out = await _reject(esc, ctx, note)
    elif _approvable_terms(esc, ctx) is not None:
        out = await _approve_terms(esc, ctx, note)
    else:
        out = await _approve_without_terms(esc, ctx, note)
    return {**fresh, **out}


def _after(ctx: Ctx) -> str:
    """Where a refusal or a vague yes goes: answer the brand's newer words first, if any."""
    return "understand" if ctx.unprocessed else "negotiate"


def _approvable_terms(esc: Escalation, ctx: Ctx) -> dict[str, Any] | None:
    raw = esc.proposal.get("terms")
    if raw is None or not approvable(
        Terms.model_validate(raw), ctx.profile, ctx.commitments, ctx.today
    ):
        return None
    return raw


async def _relay_post_close(
    esc: Escalation, decision: str | None, approve: bool, note: str
) -> dict[str, Any]:
    async with session_scope() as s:
        await mark_answered(s, esc.id, {"decision": decision, "note": note})
    said = note or ("Yes." if approve else "No.")
    # Only a written note is relayed verbatim; a bare yes/no is phrased by the writer.
    stage = {"kind": "relay", "facts": {"creator_answer": said}, "extra_text": note or None}
    return {"stage": stage, "route": "reply"}


async def _approve_terms(esc: Escalation, ctx: Ctx, note: str) -> dict[str, Any]:
    """A yes to exact terms: store the hash-bound approval, then send those terms (the commit
    re-checks everything)."""
    try:
        async with session_scope() as s:
            await grant_approval(s, escalation_id=esc.id, today=ctx.today)
    except ApprovalError:
        # Already granted by an earlier attempt of this same answer (a replay): fine.
        if not (esc.status == "answered" and (esc.answer or {}).get("decision") == "approve"):
            raise
    if ctx.unprocessed:
        return {"route": "understand", "creator_note": note or None}
    stage = {
        "kind": "offer",
        "terms": esc.proposal.get("terms"),
        "rationale": "The creator approved these exact terms.",
    }
    return {"stage": stage, "route": "reply"}


async def _approve_without_terms(esc: Escalation, ctx: Ctx, note: str) -> dict[str, Any]:
    """A yes with nothing exact to approve is guidance, never a blank cheque."""
    async with session_scope() as s:
        await mark_answered(s, esc.id, {"decision": "approve", "note": note, "without_terms": True})
    said = (
        "The creator said yes, but there were no exact terms to approve"
        + (f" (the creator's words: {note})" if note else "")
        + ". Propose terms within the rules, or ask the brand for what is missing."
    )
    return {"creator_note": said, "route": _after(ctx)}


async def _reject(esc: Escalation, ctx: Ctx, note: str) -> dict[str, Any]:
    try:
        async with session_scope() as s:
            await reject_escalation(s, escalation_id=esc.id)
    except ApprovalError:
        pass  # already answered: the refusal stands
    said = (
        "The creator declined the exception"
        + (f": {note}" if note else ".")
        + " Stay within the rules or decline."
    )
    return {"creator_note": said, "route": _after(ctx)}
