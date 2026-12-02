"""Reading the brand's message: what they want, and where the conversation goes next.

understand -> spam | withdraw | post_close | ack | decline | close | negotiate | noop
"""

from typing import Any

from app.agent import templates
from app.agent.context import Ctx, load_ctx
from app.agent.guard import acceptance_adds_terms
from app.agent.nodes.common import (
    conversation_id,
    finish,
    ground,
    language_of,
    per_piece_to_total,
    without_fees,
)
from app.agent.schemas import Understanding, draft_to_terms
from app.agent.state import Deps, State
from app.agent.tracing import Tracer
from app.db import session_scope
from app.domain.merge import merge_brand_terms, states_new_terms
from app.domain.policy import Code, Kind, evaluate
from app.domain.terms import Presence, Surcharge, Terms
from app.models import Message
from app.services.commit import record_brand_offer
from app.services.conversations import add_message, lock_conversation
from app.services.deal_sheet import save_brand_terms

IGNORED_AFTER_CLOSE = ("spam", "nonsense", "accept_clean", "withdraw", "smalltalk")


async def understand(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    cid = conversation_id(state)
    async with session_scope() as s:
        ctx = await load_ctx(s, cid)
    upto = max((m.seq for m in ctx.messages), default=0)
    if not ctx.unprocessed:
        return {"route": "noop", "upto_seq": upto}

    u = await deps.llms.understand(ctx, tr)
    last = ctx.unprocessed[-1]
    base = {
        "language": language_of(u.language),
        "upto_seq": upto,
        "acceptance_message_id": str(last.id),
    }
    intent, merged = await _record(ctx, u, tr)
    await tr.emit(
        "decision",
        "understood",
        output={"intent": intent, "summary": u.summary, "evidence": u.evidence},
    )
    return {**base, **await _route(ctx, u, intent, merged, tr)}


async def _record(ctx: Ctx, u: Understanding, tr: Tracer) -> tuple[str, Terms | None]:
    """Store what the brand said (intent, their terms, the conversation status) and return the
    final intent and the brand's merged terms."""
    closed = ctx.status == "closed"
    merged = ctx.brand_terms
    new: Terms | None = None
    intent = u.intent
    async with session_scope() as s:
        msg = await s.get(Message, ctx.unprocessed[-1].id, populate_existing=True)
        if not closed and u.terms is not None:
            try:
                new = draft_to_terms(u.terms)
            except ValueError as exc:
                await tr.emit("decision", "terms_rejected", output={"error": str(exc)})
            if new is not None and u.currency.strip().upper() != "USD":
                # Rate cards are in USD: never read "€1,200" as $1,200. The scope still counts;
                # the agent answers with its own price in USD.
                new = without_fees(new)
                await tr.emit(
                    "decision", "non_usd_amounts_ignored", output={"currency": u.currency}
                )
            if new is not None:
                new = ground(new, [m.content for m in ctx.messages if m.role == "brand"])
            if new is not None and u.fee_per_deliverable:
                new = per_piece_to_total(new)
                await tr.emit("decision", "per_piece_fee", output={"content_fee": new.content_fee})
        intent = await _check_acceptance(ctx, intent, new, tr)
        msg.intent = intent
        msg.refers_offer_id = ctx.offer_id if (u.refers_to_current_offer and ctx.offer_id) else None
        if new is not None:
            merged = merge_brand_terms(ctx.brand_terms, new)
            if merged != ctx.brand_terms:
                await save_brand_terms(s, ctx.conversation_id, merged, u.summary)
                if merged.content_fee is not None or merged.lines:
                    await record_brand_offer(s, ctx.conversation_id, merged)
        if not closed:
            conv = await lock_conversation(s, ctx.conversation_id)
            if conv.status in ("new", "declined", "spam", "lost"):
                conv.status = "qualifying"
            if intent in ("spam", "nonsense"):
                conv.filtered_reason = u.spam_reason or intent
    return intent, merged


async def _check_acceptance(ctx: Ctx, intent: str, new: Terms | None, tr: Tracer) -> str:
    """ "Deal! but with 90 days of ads" is a counter, not an acceptance: the message that closes
    a deal must not state any term different from our offer."""
    if intent != "accept_clean" or ctx.offer_terms is None:
        return intent
    if new is not None and states_new_terms(new, ctx.offer_terms):
        await tr.emit("decision", "acceptance_changes_terms", output={"terms": new})
        return "accept_conditional"
    brand_text = " ".join(m.content for m in ctx.unprocessed if m.role == "brand")
    if acceptance_adds_terms(brand_text, ctx.offer_terms):
        # The model said "clean" but the text carries a number or a "free/included" phrase
        # that is not on our card: never close on that.
        await tr.emit("decision", "acceptance_text_adds_terms", output={})
        return "accept_conditional"
    return intent


async def _route(
    ctx: Ctx, u: Understanding, intent: str, merged: Terms | None, tr: Tracer
) -> dict[str, Any]:
    if ctx.status == "closed":  # only a real request after the close reaches the creator
        return {"route": "ack" if intent in IGNORED_AFTER_CLOSE else "post_close"}
    if intent in ("spam", "nonsense"):
        return {"route": "spam"}
    if intent == "withdraw":
        return {"route": "withdraw"}
    if merged is not None:
        declined = await _decline_if_blocked(ctx, merged, tr)
        if declined:
            return declined
    if intent == "accept_clean" and ctx.offer_id and u.refers_to_current_offer:
        return {"route": "close"}
    return {"route": "negotiate"}


async def _decline_if_blocked(ctx: Ctx, merged: Terms, tr: Tracer) -> dict[str, Any] | None:
    """A blocked category or a clash with a commitment ends the conversation politely, decided
    in code. If only the exclusivity the brand asked for causes the block, the deal is not
    dead: counter without exclusivity (the tools still check every offer)."""
    blocks = _blocks(ctx, merged)
    if blocks and merged.exclusivity.status == Presence.REQUESTED:
        no_excl = merged.model_copy(update={"exclusivity": Surcharge(status=Presence.NONE)})
        if not _blocks(ctx, no_excl):
            await tr.emit("decision", "exclusivity_clash_counter", output={})
            return None
    if not blocks:
        return None
    clash = next((v for v in blocks if v.code == Code.COMMITMENT_CLASH), None)
    action = {
        "type": "decline",
        "reason": "commitment_clash" if clash else "blocked_category",
        "reopen_after": clash.data.get("ends_on") if clash else None,
        "internal": [v.message for v in blocks],
    }
    await tr.emit("decision", "decline_blocked", output=action)
    facts = {"reason": action["reason"], "reopen_after": action["reopen_after"]}
    return {"route": "decline", "action": action, "stage": {"kind": "decline", "facts": facts}}


def _blocks(ctx: Ctx, terms: Terms) -> list:
    ev = evaluate(terms, ctx.profile, ctx.commitments, ctx.today)
    return [v for v in ev.violations if v.kind == Kind.BLOCK]


# ---- simple exits ------------------------------------------------------------------------
async def ack_closed(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    async with session_scope() as s:
        await finish(s, conversation_id(state), state.get("upto_seq"))
    return {"route": "end"}


async def mark_spam(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    async with session_scope() as s:
        await finish(s, conversation_id(state), state.get("upto_seq"), status="spam")
    return {"route": "end"}


async def withdraw(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    cid = conversation_id(state)
    async with session_scope() as s:
        ctx = await load_ctx(s, cid)
        text = templates.render(
            "farewell", state.get("language", "en"), first=ctx.creator_first_name
        )
        await add_message(s, cid, role="agent", content=text)
        await finish(s, cid, state.get("upto_seq"), status="lost")
    return {"route": "end"}
