"""The negotiation graph (PLAN section 4).

    understand -> route -+-> spam | withdraw | post_close | decline | close | negotiate
    negotiate -> propose | ask | decline -> reply   ;   escalate -> prepare_escalation
    reply -> guard -> commit (commit_offer / commit_agreement) -> END
    prepare_escalation -> await_creator (interrupt) -> apply_answer -> ...

Design rules:
* the domain tables are the truth; each node re-reads them (`load_ctx`). The checkpoint
  only holds control flow: which phase, which escalation, staged decisions;
* `await_creator` does nothing but `interrupt()`: LangGraph re-runs a node from its first
  line when it resumes, so no side effect may sit before the interrupt;
* only `services/commit.py` creates offers and agreements; the graph just asks it.
"""

import re
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent import templates
from app.agent.context import load_ctx
from app.agent.guard import CONFIRM, LEAK, acceptance_adds_terms, parse_amount, run_guard
from app.agent.llm import LLMRefusal, LLMs
from app.agent.schemas import draft_to_terms
from app.agent.toolbox import Toolbox
from app.agent.tracing import Tracer
from app.config import Settings
from app.db import session_scope
from app.domain.authorize import approvable, authorize
from app.domain.card import offer_card
from app.domain.merge import merge_brand_terms, states_new_terms
from app.domain.policy import Code, Kind, evaluate
from app.domain.terms import Presence, Surcharge, Terms
from app.models import Message
from app.services.approvals import ApprovalError, grant_approval, reject_escalation
from app.services.commit import commit_agreement, commit_offer, record_brand_offer
from app.services.conversations import add_message, lock_conversation
from app.services.deal_sheet import save_brand_terms
from app.services.escalations import (
    escalation_id_for,
    get_escalation,
    mark_answered,
    reasons_from,
    upsert_escalation,
)
from app.textutil import forbids_emoji, strip_emoji


class State(TypedDict, total=False):
    conversation_id: str
    input_id: str
    run_id: str
    thread_id: str
    route: str
    language: str
    upto_seq: int
    action: dict[str, Any] | None
    stage: dict[str, Any] | None
    acceptance_message_id: str | None
    escalation_id: str | None
    escalation_kind: str | None
    creator_note: str | None
    answer: dict[str, Any] | None
    result: dict[str, Any] | None
    esc_n: int


@dataclass
class Deps:
    llms: LLMs
    settings: Settings


def _numbers_in(text: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for m in re.finditer(r"(\d[\d.,]*\d|\d)(\s?[kK]\b)?", text):
        v = parse_amount(m.group(1), bool(m.group(2)))
        if v is not None:
            out.add(v)
    return out


def _ground(terms: Terms, brand_texts: list[str]) -> Terms:
    """A money amount the brand never wrote is dropped (the model must not invent budgets)."""
    said: set[Decimal] = set()
    for t in brand_texts:
        said |= _numbers_in(t)

    def ok(v: Decimal | None) -> bool:
        return v is not None and v in said

    update: dict[str, Any] = {}
    if terms.content_fee is not None and not ok(terms.content_fee):
        update["content_fee"] = None
    if terms.usage.fee is not None and not ok(terms.usage.fee):
        update["usage"] = terms.usage.model_copy(update={"fee": None})
    if terms.exclusivity.fee is not None and not ok(terms.exclusivity.fee):
        update["exclusivity"] = terms.exclusivity.model_copy(update={"fee": None})
    return terms.model_copy(update=update) if update else terms


def _proposal(terms: Terms | None, ctx) -> dict[str, Any] | None:
    """Escalate with exact terms only when they are approvable (not blocked, fully decided)."""
    if terms is None or not approvable(terms, ctx.profile, ctx.commitments, ctx.today):
        return None
    return terms.model_dump(mode="json")


def _lang(u_lang: str | None) -> str:
    return u_lang if u_lang in ("es", "pt") else "en"


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver):
    llms = deps.llms

    def tracer_of(state: State) -> Tracer:
        return Tracer(
            uuid.UUID(state["conversation_id"]),
            uuid.UUID(state["run_id"]),
            uuid.UUID(state["input_id"]) if state.get("input_id") else None,
        )

    def traced(name: str, fn):
        async def wrapper(state: State) -> dict[str, Any]:
            tr = tracer_of(state)
            async with tr.span("node", name, input={"route": state.get("route")}) as sp:
                out = await fn(state, tr)
                sp.output = {
                    k: v for k, v in out.items() if k in ("route", "language", "escalation_id")
                }
                return out

        return wrapper

    async def finish(
        s, cid: uuid.UUID, upto_seq: int | None, status: str | None = None, **fields: Any
    ) -> None:
        conv = await lock_conversation(s, cid)
        if upto_seq is not None:
            conv.last_processed_seq = max(conv.last_processed_seq, upto_seq)
        if status:
            conv.status = status
        for k, v in fields.items():
            setattr(conv, k, v)
        await s.flush()

    # ------------------------------------------------------------------ understand
    async def understand(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
        upto = max((m.seq for m in ctx.messages), default=0)
        if not ctx.unprocessed:
            return {"route": "noop", "upto_seq": upto}

        u = await llms.understand(ctx, tr)
        language = _lang(u.language)
        last = ctx.unprocessed[-1]
        base = {"language": language, "upto_seq": upto, "acceptance_message_id": str(last.id)}
        closed = ctx.status == "closed"
        merged = ctx.brand_terms
        intent = u.intent
        new: Terms | None = None
        async with session_scope() as s:
            msg = await s.get(Message, last.id, populate_existing=True)
            if not closed and u.terms is not None:
                try:
                    new = draft_to_terms(u.terms)
                except ValueError as exc:
                    await tr.emit("decision", "terms_rejected", output={"error": str(exc)})
                if new is not None:
                    new = _ground(new, [m.content for m in ctx.messages if m.role == "brand"])
            # "Deal! but with 90 days of ads" is a counter, not an acceptance: the message that
            # closes a deal must not state any term different from our offer.
            if (
                intent == "accept_clean"
                and new is not None
                and ctx.offer_terms is not None
                and states_new_terms(new, ctx.offer_terms)
            ):
                intent = "accept_conditional"
                await tr.emit("decision", "acceptance_changes_terms", output={"terms": new})
            elif (
                intent == "accept_clean"
                and ctx.offer_terms is not None
                and acceptance_adds_terms(
                    " ".join(m.content for m in ctx.unprocessed if m.role == "brand"),
                    ctx.offer_terms,
                )
            ):
                # The model said "clean" but the text carries a number or a "free/included"
                # phrase that is not on our card: never close on that.
                intent = "accept_conditional"
                await tr.emit("decision", "acceptance_text_adds_terms", output={})
            msg.intent = intent
            msg.refers_offer_id = (
                ctx.offer_id if (u.refers_to_current_offer and ctx.offer_id) else None
            )
            if new is not None:
                merged = merge_brand_terms(ctx.brand_terms, new)
                if merged != ctx.brand_terms:
                    await save_brand_terms(s, cid, merged, u.summary)
                    if merged.content_fee is not None or merged.lines:
                        await record_brand_offer(s, cid, merged)
            if not closed:
                conv = await lock_conversation(s, cid)
                if conv.status in ("new", "declined", "spam", "lost"):
                    conv.status = "qualifying"
                if intent in ("spam", "nonsense"):
                    conv.filtered_reason = u.spam_reason or intent
        await tr.emit(
            "decision",
            "understood",
            output={"intent": intent, "summary": u.summary, "evidence": u.evidence},
        )

        if closed:  # only a real request after the close reaches the creator; "thanks" does not
            ignore = intent in ("spam", "nonsense", "accept_clean", "withdraw", "smalltalk")
            return {**base, "route": "ack" if ignore else "post_close"}
        if intent in ("spam", "nonsense"):
            return {**base, "route": "spam"}
        if intent == "withdraw":
            return {**base, "route": "withdraw"}
        if merged is not None:
            ev = evaluate(merged, ctx.profile, ctx.commitments, ctx.today)
            blocks = [v for v in ev.violations if v.kind == Kind.BLOCK]
            if blocks and merged.exclusivity.status == Presence.REQUESTED:
                # If only the exclusivity the brand asked for causes the block, the deal is not
                # dead: counter without exclusivity (the tools still check every offer).
                no_excl = merged.model_copy(update={"exclusivity": Surcharge(status=Presence.NONE)})
                still = [
                    v
                    for v in evaluate(no_excl, ctx.profile, ctx.commitments, ctx.today).violations
                    if v.kind == Kind.BLOCK
                ]
                if not still:
                    await tr.emit("decision", "exclusivity_clash_counter", output={})
                    blocks = []
            if blocks:
                clash = next((v for v in blocks if v.code == Code.COMMITMENT_CLASH), None)
                action = {
                    "type": "decline",
                    "reason": "commitment_clash" if clash else "blocked_category",
                    "reopen_after": clash.data.get("ends_on") if clash else None,
                    "internal": [v.message for v in blocks],
                }
                await tr.emit("decision", "decline_blocked", output=action)
                return {
                    **base,
                    "route": "decline",
                    "action": action,
                    "stage": {
                        "kind": "decline",
                        "facts": {
                            "reason": action["reason"],
                            "reopen_after": action["reopen_after"],
                        },
                    },
                }
        if intent == "accept_clean" and ctx.offer_id and u.refers_to_current_offer:
            return {**base, "route": "close"}
        return {**base, "route": "negotiate"}

    async def ack_closed(state: State, tr: Tracer) -> dict[str, Any]:
        async with session_scope() as s:
            await finish(s, uuid.UUID(state["conversation_id"]), state.get("upto_seq"))
        return {"route": "end"}

    # ------------------------------------------------------------------ simple exits
    async def mark_spam(state: State, tr: Tracer) -> dict[str, Any]:
        async with session_scope() as s:
            await finish(
                s, uuid.UUID(state["conversation_id"]), state.get("upto_seq"), status="spam"
            )
        return {"route": "end"}

    async def withdraw(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
            text = templates.render(
                "farewell", state.get("language", "en"), first=ctx.creator_first_name
            )
            await add_message(s, cid, role="agent", content=text)
            await finish(s, cid, state.get("upto_seq"), status="lost")
        return {"route": "end"}

    # ------------------------------------------------------------------ negotiate
    async def negotiate(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
        if ctx.status in ("new", "qualifying"):
            async with session_scope() as s:
                await finish(s, cid, None, status="negotiating")
        box = Toolbox(ctx, tr)
        action = await llms.negotiate(ctx, box, tr, creator_note=state.get("creator_note"))
        if action is None:
            last = ctx.unprocessed[-1].content if ctx.unprocessed else ""
            action = {
                "type": "escalate",
                "reason": "The assistant could not decide on its own.",
                "recommendation": "Please review the conversation and tell me how to proceed.",
                "brand_quote": last,
                "proposal": None,
            }
            await tr.emit("decision", "negotiate_fallback_escalation", output=action)
        t = action["type"]
        if t == "propose":
            stage = {"kind": "offer", "terms": action["terms"], "rationale": action["rationale"]}
            return {"action": action, "stage": stage, "route": "reply", "creator_note": None}
        if t == "decline":
            stage = {
                "kind": "decline",
                "facts": {"reason": action["reason"], "reopen_after": action["reopen_after"]},
            }
            return {"action": action, "stage": stage, "route": "reply", "creator_note": None}
        if t == "ask":
            stage = {"kind": "ask", "facts": {"missing": action["missing"], "note": action["note"]}}
            return {"action": action, "stage": stage, "route": "reply", "creator_note": None}
        return {"action": action, "route": "escalate", "creator_note": None}

    # ------------------------------------------------------------------ close
    async def close_deal(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
        terms = ctx.offer_terms
        if terms is None or ctx.offer_id is None:
            return {"route": "negotiate"}
        auth = authorize(
            terms, ctx.profile, ctx.commitments, ctx.approvals, ctx.today, closing=True
        )
        await tr.emit(
            "decision", "authorize_before_close", output={"ok": auth.ok, "reasons": auth.reasons}
        )
        if auth.incomplete == ["go_live"] and not auth.blocked and not auth.uncovered:
            # A yes to a priced offer that has no date yet: an agreement must say when, and the
            # terms are hashed, so the date goes into a NEW card. Ask for it; nothing closes.
            note = "The brand accepted the price. Ask for the go-live date for the final card."
            action = {"type": "ask", "missing": ["go_live"], "note": note}
            stage = {"kind": "ask", "facts": {"missing": ["go_live"], "note": note}}
            return {"action": action, "stage": stage, "route": "reply"}
        if not auth.ok:
            action = {
                "type": "escalate",
                "reason": "The brand accepted, but the terms no longer fit your current rules: "
                + "; ".join(auth.reasons or ["missing information"]),
                "recommendation": "Approve these exact terms, or tell me what to counter.",
                "brand_quote": ctx.unprocessed[-1].content if ctx.unprocessed else "",
                "proposal": _proposal(terms, ctx),
            }
            return {"action": action, "route": "escalate"}
        stage = {
            "kind": CONFIRM,
            "terms": terms.model_dump(mode="json"),
            "offer_id": str(ctx.offer_id),
        }
        return {"stage": stage, "route": "reply"}

    # ------------------------------------------------------------------ reply (+ guard + commit)
    async def reply(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        stage = state["stage"] or {}
        kind = stage["kind"]
        language = state.get("language", "en")
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
        terms = Terms.model_validate(stage["terms"]) if stage.get("terms") else None
        facts = stage.get("facts") or (offer_card(terms, ctx.profile) if terms else {})
        plan = {"kind": kind, "facts": facts, "rationale": stage.get("rationale")}

        text, feedback = None, None
        # The creator's own words go out exactly as she wrote them (her screen promises that):
        # no model rewrite, so nothing can be added to them. Only text that looks meant for us
        # (internal vocabulary) falls back to the neutral template below.
        own = stage.get("extra_text") if kind == "relay" else None
        if own and not LEAK.search(own):
            text = templates.render("relay_note", language, first=ctx.creator_first_name, note=own)
            await tr.emit("decision", "relayed_verbatim", output={"kind": kind})
        for _ in range(0 if text else 3):  # a third try is cheap; the template is the last resort
            try:
                draft = await llms.write(ctx, plan, language, feedback, tr)
            except LLMRefusal:
                feedback = ["writer_refused"]
                break
            if forbids_emoji(ctx.profile.voice):
                draft = strip_emoji(draft)  # "no emojis" is enforced here, not only asked
            verdict = await run_guard(
                llms, tr, ctx, draft, terms, kind, extra_text=stage.get("extra_text")
            )
            if verdict.ok:
                text = draft
                break
            feedback = verdict.reasons
        if text is None:
            # The creator's own words need no guard: a human wrote them.
            creator_words = stage.get("extra_text") if kind == "relay" else None
            if creator_words and LEAK.search(creator_words):
                creator_words = None  # she may have written something meant for us, not the brand
            text = templates.render(
                "relay_note" if creator_words else kind,
                language,
                first=ctx.creator_first_name,
                missing=(facts or {}).get("missing"),
                note=creator_words or "",
                total=terms.total() if kind == "offer" and terms is not None else None,
            )
            await tr.emit(
                "decision", "used_safe_template", output={"kind": kind, "reasons": feedback}
            )

        upto = state.get("upto_seq")
        res = None
        name = f"send_{kind}"
        async with session_scope() as s:
            if kind == "offer":
                name = "commit_offer"
                res = await commit_offer(
                    s, cid, terms, text, ctx.today, upto_seq=state.get("upto_seq")
                )
            elif kind == CONFIRM:
                name = "commit_agreement"
                res = await commit_agreement(
                    s,
                    cid,
                    uuid.UUID(stage["offer_id"]),
                    uuid.UUID(state["acceptance_message_id"]),
                    text,
                    ctx.today,
                )
            else:
                await add_message(s, cid, role="agent", content=text)
                status = {"decline": "declined", "ask": "qualifying"}.get(kind)
                extra: dict[str, Any] = {}
                if kind == "decline":
                    extra["filtered_reason"] = f"declined: {facts.get('reason')}"
                await finish(s, cid, upto, status=status, **extra)
            if res is not None and res.ok:
                await finish(s, cid, upto)  # a rejected commit wrote nothing; nothing to advance
        if res is None:
            await tr.emit("commit", name, output={"ok": True})
            if kind == "relay":  # the brand may have written while we waited for the creator
                async with session_scope() as s:
                    after = await load_ctx(s, cid)
                if after.unprocessed:
                    return {"route": "understand", "result": {"sent": kind}}
            return {"route": "end", "result": {"sent": kind}}
        await tr.emit(
            "commit",
            name,
            output={
                "ok": res.ok,
                "reason": res.reason,
                "created": res.created,
                "problems": res.authorization.reasons if res.authorization else None,
            },
        )
        if res.ok:
            return {"route": "end", "result": {"sent": kind}}
        if res.reason == "stale_brand_message":  # the brand wrote meanwhile: answer that instead
            return {"route": "understand", "result": {"sent": None}}
        problems = "; ".join(res.authorization.reasons if res.authorization else [])
        escalate = {
            "type": "escalate",
            "reason": f"I could not send this automatically ({res.reason}): {problems}",
            "recommendation": "Approve these exact terms or tell me how to proceed.",
            "brand_quote": ctx.unprocessed[-1].content if ctx.unprocessed else "",
            "proposal": _proposal(terms, ctx),
        }
        return {"action": escalate, "route": "escalate"}

    # ------------------------------------------------------------------ escalation
    async def prepare_escalation(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        action = state["action"] or {}
        input_id = uuid.UUID(state["input_id"])
        kind = "post_close" if state.get("route") == "post_close_escalation" else "approval"
        n = int(state.get("esc_n") or 0) + 1  # a replay reuses n; a new escalation gets n+1
        terms = Terms.model_validate(action["proposal"]) if action.get("proposal") else None
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
            if terms is not None and _proposal(terms, ctx) is None:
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
                    "language": state.get("language", "en"),
                    "profile_version": ctx.profile_version,
                },
            )
            text = templates.render(
                "post_close" if kind == "post_close" else "wait",
                state.get("language", "en"),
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
        return {
            "escalation_id": str(esc.id),
            "escalation_kind": kind,
            "route": "await",
            "esc_n": n,
        }

    async def post_close(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
        request = ctx.unprocessed[-1].content if ctx.unprocessed else ""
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

    async def apply_answer(state: State, tr: Tracer) -> dict[str, Any]:
        cid = uuid.UUID(state["conversation_id"])
        ans = state["answer"] or {}
        fresh: dict[str, Any] = {"run_id": str(uuid.uuid4())}  # the Inspector shows a new run
        if ans.get("input_id"):
            fresh["input_id"] = ans["input_id"]
        esc_id = uuid.UUID(ans["escalation_id"])
        approve = ans.get("decision") == "approve"
        note = ans.get("note") or ""
        async with session_scope() as s:
            ctx = await load_ctx(s, cid)
            esc = await get_escalation(s, esc_id)
        if esc is None:
            raise ApprovalError("escalation not found")

        if esc.kind == "post_close":
            async with session_scope() as s:
                await mark_answered(s, esc_id, {"decision": ans.get("decision"), "note": note})
            said = note or ("Yes." if approve else "No.")
            # Only a written note is relayed verbatim; a bare yes/no is phrased by the writer.
            stage = {"kind": "relay", "facts": {"creator_answer": said}, "extra_text": note or None}
            return {**fresh, "stage": stage, "route": "reply"}

        raw = esc.proposal.get("terms")
        usable = raw is not None and approvable(
            Terms.model_validate(raw), ctx.profile, ctx.commitments, ctx.today
        )
        after = "understand" if ctx.unprocessed else "negotiate"
        if approve and usable:
            try:
                async with session_scope() as s:
                    await grant_approval(s, escalation_id=esc_id, today=ctx.today)
            except ApprovalError:
                if not (
                    esc.status == "answered" and (esc.answer or {}).get("decision") == "approve"
                ):
                    raise
            if ctx.unprocessed:
                return {**fresh, "route": "understand", "creator_note": note or None}
            stage = {
                "kind": "offer",
                "terms": raw,
                "rationale": "The creator approved these exact terms.",
            }
            return {**fresh, "stage": stage, "route": "reply"}

        if approve:  # a yes with nothing exact to approve is guidance, never a blank cheque
            async with session_scope() as s:
                await mark_answered(
                    s, esc_id, {"decision": "approve", "note": note, "without_terms": True}
                )
            said = (
                "The creator said yes, but there were no exact terms to approve"
                + (f" (the creator's words: {note})" if note else "")
                + ". Propose terms within the rules, or ask the brand for what is missing."
            )
            return {**fresh, "creator_note": said, "route": after}

        try:
            async with session_scope() as s:
                await reject_escalation(s, escalation_id=esc_id)
        except ApprovalError:
            pass
        said = (
            "The creator declined the exception"
            + (f": {note}" if note else ".")
            + " Stay within the rules or decline."
        )
        return {**fresh, "creator_note": said, "route": after}

    # ------------------------------------------------------------------ wiring
    g = StateGraph(State)
    for name, fn in [
        ("understand", understand),
        ("mark_spam", mark_spam),
        ("withdraw", withdraw),
        ("ack_closed", ack_closed),
        ("negotiate", negotiate),
        ("close_deal", close_deal),
        ("reply", reply),
        ("prepare_escalation", prepare_escalation),
        ("post_close", post_close),
        ("apply_answer", apply_answer),
    ]:
        g.add_node(name, traced(name, fn))
    g.add_node("await_creator", await_creator)

    g.add_edge(START, "understand")
    g.add_conditional_edges(
        "understand",
        lambda s: s["route"],
        {
            "spam": "mark_spam",
            "withdraw": "withdraw",
            "post_close": "post_close",
            "close": "close_deal",
            "negotiate": "negotiate",
            "decline": "reply",
            "noop": END,
            "ack": "ack_closed",
        },
    )
    g.add_edge("mark_spam", END)
    g.add_edge("ack_closed", END)
    g.add_edge("withdraw", END)
    g.add_conditional_edges(
        "negotiate", lambda s: s["route"], {"reply": "reply", "escalate": "prepare_escalation"}
    )
    g.add_conditional_edges(
        "close_deal",
        lambda s: s["route"],
        {"reply": "reply", "escalate": "prepare_escalation", "negotiate": "negotiate"},
    )
    g.add_conditional_edges(
        "reply",
        lambda s: s["route"],
        {"escalate": "prepare_escalation", "understand": "understand", "end": END},
    )
    g.add_edge("post_close", "prepare_escalation")
    g.add_edge("prepare_escalation", "await_creator")
    g.add_edge("await_creator", "apply_answer")
    g.add_conditional_edges(
        "apply_answer",
        lambda s: s["route"],
        {"reply": "reply", "understand": "understand", "negotiate": "negotiate"},
    )
    return g.compile(checkpointer=checkpointer)
