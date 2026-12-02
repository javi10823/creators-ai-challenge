"""The creator answered with free text ("offer them 1,000 if they add a story").

The model turns it into EXACT terms and we store them as a new pending escalation: the
creator sees precisely what they would be approving and confirms THAT stored draft by id.
The backend never approves what the client sends, only what was persisted."""

import uuid
from typing import Any

from app.agent.context import load_ctx
from app.agent.llm import LLMs
from app.agent.schemas import draft_to_terms
from app.agent.tracing import Tracer
from app.db import session_scope
from app.domain.card import offer_card
from app.domain.policy import evaluate
from app.domain.pricing import fill_surcharges
from app.domain.terms import Terms
from app.services.conversations import lock_conversation
from app.services.escalations import get_escalation, mark_answered, reasons_from, upsert_escalation


async def interpret_instruction(
    llms: LLMs, escalation_id: uuid.UUID, instruction: str
) -> dict[str, Any]:
    async with session_scope() as s:
        esc = await get_escalation(s, escalation_id)
        if esc is None or esc.status != "pending" or esc.kind != "approval":
            raise ValueError("escalation is not a pending approval request")
        ctx = await load_ctx(s, esc.conversation_id)
        proposal = esc.proposal.get("terms")
        thread_id = esc.proposal["thread_id"]
        root = esc.proposal.get("derived_from") or str(escalation_id)
        brand_quote = esc.brand_quote
    tracer = Tracer(esc.conversation_id, uuid.uuid4(), None)
    result = await llms.interpret(ctx, proposal, instruction, tracer)
    if not result.understood or result.terms is None:
        return {
            "understood": False,
            "question": result.question or "Could you give me the exact terms?",
        }
    try:
        drafted: Terms = draft_to_terms(result.terms)
    except ValueError as exc:
        return {"understood": False, "question": f"I could not read those terms: {exc}"}
    new_id = uuid.uuid4()
    async with session_scope() as s:
        await lock_conversation(s, esc.conversation_id)
        current = await get_escalation(s, escalation_id)
        if current is None or current.status != "pending":  # someone answered meanwhile
            raise ValueError("escalation was already answered")
        # The creator may have edited the profile while the model was reading: price and check
        # against the rules in force now, and record the version the creator will be shown.
        ctx = await load_ctx(s, esc.conversation_id)
        terms = fill_surcharges(drafted, ctx.profile)
        violations = evaluate(terms, ctx.profile, ctx.commitments, ctx.today).violations
        await upsert_escalation(
            s,
            escalation_id=new_id,
            conversation_id=esc.conversation_id,
            kind="approval",
            brand_quote=brand_quote,
            terms=terms,
            reasons=reasons_from(violations, f"Your instruction: {instruction}"),
            thread_id=thread_id,
            extra={
                "derived_from": root,
                "instruction": instruction,
                "profile_version": ctx.profile_version,
            },
        )
        await mark_answered(
            s,
            escalation_id,
            {"decision": "instruct", "note": instruction, "superseded_by": str(new_id)},
        )
    await tracer.emit(
        "decision",
        "instruction_interpreted",
        output={"new_escalation": str(new_id), "summary": result.summary},
    )
    return {
        "understood": True,
        "escalation_id": str(new_id),
        "summary": result.summary,
        "card": offer_card(terms, ctx.profile),
        "needs_approval": [v.message for v in violations],
    }
