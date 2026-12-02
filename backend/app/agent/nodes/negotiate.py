"""Choosing the move. The model picks one action through the tools (which check every offer
in code); closing is decided in code, never by the model.

    negotiate -> reply (offer | ask | decline) | escalate
    close_deal -> reply (confirm | ask for the date) | escalate | negotiate
"""

from typing import Any

from app.agent.context import load_ctx
from app.agent.guard import CONFIRM
from app.agent.nodes.common import conversation_id, finish, last_brand_words, proposal_for
from app.agent.state import Deps, State
from app.agent.toolbox import Toolbox
from app.agent.tracing import Tracer
from app.db import session_scope
from app.domain.authorize import authorize


async def negotiate(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    cid = conversation_id(state)
    async with session_scope() as s:
        ctx = await load_ctx(s, cid)
    if ctx.status in ("new", "qualifying"):
        async with session_scope() as s:
            await finish(s, cid, None, status="negotiating")
    box = Toolbox(ctx, tr)
    action = await deps.llms.negotiate(ctx, box, tr, creator_note=state.get("creator_note"))
    if action is None:
        action = {
            "type": "escalate",
            "reason": "The assistant could not decide on its own.",
            "recommendation": "Please review the conversation and tell me how to proceed.",
            "brand_quote": last_brand_words(ctx),
            "proposal": None,
        }
        await tr.emit("decision", "negotiate_fallback_escalation", output=action)
    stage = _stage_for(action)
    if stage is None:
        return {"action": action, "route": "escalate", "creator_note": None}
    return {"action": action, "stage": stage, "route": "reply", "creator_note": None}


def _stage_for(action: dict[str, Any]) -> dict[str, Any] | None:
    """What the writer is asked to say for the chosen action (None: it goes to the creator)."""
    t = action["type"]
    if t == "propose":
        return {"kind": "offer", "terms": action["terms"], "rationale": action["rationale"]}
    if t == "decline":
        facts = {"reason": action["reason"], "reopen_after": action["reopen_after"]}
        return {"kind": "decline", "facts": facts}
    if t == "ask":
        return {"kind": "ask", "facts": {"missing": action["missing"], "note": action["note"]}}
    return None


async def close_deal(state: State, tr: Tracer, deps: Deps) -> dict[str, Any]:
    async with session_scope() as s:
        ctx = await load_ctx(s, conversation_id(state))
    terms = ctx.offer_terms
    if terms is None or ctx.offer_id is None:
        return {"route": "negotiate"}
    auth = authorize(terms, ctx.profile, ctx.commitments, ctx.approvals, ctx.today, closing=True)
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
            "brand_quote": last_brand_words(ctx),
            "proposal": proposal_for(terms, ctx),
        }
        return {"action": action, "route": "escalate"}
    stage = {"kind": CONFIRM, "terms": terms.model_dump(mode="json"), "offer_id": str(ctx.offer_id)}
    return {"stage": stage, "route": "reply"}
