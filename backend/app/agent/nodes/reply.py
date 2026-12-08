"""Answering the brand: write a draft, check it with the guard, and send it through the only
write path (commit_offer / commit_agreement for anything binding).

    reply -> end | understand (the brand wrote meanwhile) | escalate (the commit refused)
"""

import uuid
from decimal import Decimal
from typing import Any

from app.agent import templates
from app.agent.context import Ctx, load_ctx
from app.agent.guard import CONFIRM, LEAK, run_guard
from app.agent.llm import LLMRefusal
from app.agent.nodes.common import conversation_id, finish, last_brand_words, proposal_for
from app.agent.state import Deps, State
from app.agent.tracing import Tracer
from app.db import session_scope
from app.domain.card import offer_card
from app.domain.pricing import content_range
from app.domain.terms import Terms
from app.services.commit import commit_agreement, commit_offer
from app.services.conversations import add_message
from app.textutil import forbids_emoji, strip_emoji

WRITER_TRIES = 3  # a third try is cheap; the template is the last resort


async def reply(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    stage = state["stage"] or {}
    async with session_scope() as s:
        ctx = await load_ctx(s, conversation_id(state))
    terms = Terms.model_validate(stage["terms"]) if stage.get("terms") else None
    text = await _write_safely(state, stage, ctx, terms, tr, deps)
    return await _send(state, stage, ctx, terms, text, tr)


def _creator_words(stage: dict[str, Any]) -> str | None:
    """The creator's own note for a relay, unless it looks meant for us (internal vocabulary)."""
    own = stage.get("extra_text") if stage["kind"] == "relay" else None
    return own if own and not LEAK.search(own) else None


async def _write_safely(
    state: State, stage: dict[str, Any], ctx: Ctx, terms: Terms | None, tr: Tracer, deps: Deps
) -> str:
    """The text that goes to the brand: the creator's words verbatim, a guarded draft, or a
    safe template. Never an unchecked draft."""
    kind = stage["kind"]
    language = state.get("language", "en")
    own = _creator_words(stage)
    if own:
        # The creator's own words go out exactly as written (her screen promises that): no
        # model rewrite, so nothing can be added to them. A human wrote them: no guard.
        await tr.emit("decision", "relayed_verbatim", output={"kind": kind})
        return templates.render("relay_note", language, first=ctx.creator_first_name, note=own)

    # A question asked while our card is live may restate that card: it is already authorized
    # and on the table, so saying it again grants nothing new. Anything else stays refused.
    card = terms if terms is not None or kind != "ask" else ctx.offer_terms
    facts = stage.get("facts") or (offer_card(terms, ctx.profile) if terms else {})
    plan = {"kind": kind, "facts": facts, "rationale": stage.get("rationale")}
    feedback: list[str] | None = None
    for _ in range(WRITER_TRIES):
        try:
            draft = await deps.llms.write(ctx, plan, language, feedback, tr)
        except LLMRefusal:
            feedback = ["writer_refused"]
            break
        if forbids_emoji(ctx.profile.voice):
            draft = strip_emoji(draft)  # "no emojis" is enforced here, not only asked
        verdict = await run_guard(
            deps.llms, tr, ctx, draft, card, kind, extra_text=stage.get("extra_text")
        )
        if verdict.ok:
            return draft
        feedback = verdict.reasons

    await tr.emit("decision", "used_safe_template", output={"kind": kind, "reasons": feedback})
    ours = [m for m in ctx.messages if m.role == "agent"]
    return templates.render(
        kind,
        language,
        first=ctx.creator_first_name,
        missing=(facts or {}).get("missing"),
        note="",
        total=_template_total(kind, terms, ctx),
        scope=_scope(terms, ctx) if kind == "offer" else None,
        followup=bool(ours),
        previous=ours[-1].content if ours else None,
    )


def _scope(terms: Terms | None, ctx: Ctx) -> str | None:
    """What an offer's total buys, in rate-card labels, so a template never leaves a bare total."""
    if terms is None or not terms.lines:
        return None
    labels = {i.key: i.label for i in ctx.profile.rate_card}
    return templates.scope_text([(x.quantity, labels.get(x.key, x.key)) for x in terms.lines])


def _template_total(kind: str, terms: Terms | None, ctx: Ctx) -> Decimal | None:
    """The one number a safe template may carry, always computed by code. An offer: the card's
    total. A question: the list price of the scope the brand asked about, so the brand is never
    left without a rate (not when it already offers list or more: quoting list would then
    undercut the creator)."""
    if kind == "offer" and terms is not None:
        return terms.total()
    bt = ctx.brand_terms
    if kind == "ask" and bt is not None and bt.lines:
        listed = content_range(ctx.profile, bt.lines)
        below_list = bt.content_fee is None or bt.content_fee < listed.list_total
        if listed.list_total > 0 and not listed.unpriced and below_list:
            return listed.list_total
    return None


async def _send(
    state: State, stage: dict[str, Any], ctx: Ctx, terms: Terms | None, text: str, tr: Tracer
) -> dict[str, Any]:
    kind = stage["kind"]
    cid = ctx.conversation_id
    upto = state.get("upto_seq")
    res = None
    name = f"send_{kind}"
    async with session_scope() as s:
        if kind == "offer":
            name = "commit_offer"
            res = await commit_offer(s, cid, terms, text, ctx.today, upto_seq=upto)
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
        else:  # ask / decline / relay: nothing binding, a plain message
            await add_message(s, cid, role="agent", content=text)
            status = {"decline": "declined", "ask": "qualifying"}.get(kind)
            if kind == "ask" and ctx.offer_id is not None:
                status = None  # a question does not take our card off the table
            extra: dict[str, Any] = {}
            if kind == "decline":
                extra["filtered_reason"] = f"declined: {(stage.get('facts') or {}).get('reason')}"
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

    problems = res.authorization.reasons if res.authorization else None
    await tr.emit(
        "commit",
        name,
        output={"ok": res.ok, "reason": res.reason, "created": res.created, "problems": problems},
    )
    if res.ok:
        return {"route": "end", "result": {"sent": kind}}
    if res.reason == "stale_brand_message":  # the brand wrote meanwhile: answer that instead
        return {"route": "understand", "result": {"sent": None}}
    escalate = {
        "type": "escalate",
        "reason": f"I could not send this automatically ({res.reason}): "
        + "; ".join(problems or []),
        "recommendation": "Approve these exact terms or tell me how to proceed.",
        "brand_quote": last_brand_words(ctx),
        "proposal": proposal_for(terms, ctx),
    }
    return {"action": escalate, "route": "escalate"}
