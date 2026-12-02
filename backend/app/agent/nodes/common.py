"""Small helpers shared by the nodes."""

import re
import uuid
from decimal import Decimal
from typing import Any

from app.agent.guard import FOREIGN_AMOUNT, parse_amount
from app.agent.state import State
from app.agent.tracing import Tracer
from app.domain.authorize import approvable
from app.domain.terms import Terms
from app.services.conversations import lock_conversation


def tracer_of(state: State) -> Tracer:
    return Tracer(
        uuid.UUID(state["conversation_id"]),
        uuid.UUID(state["run_id"]),
        uuid.UUID(state["input_id"]) if state.get("input_id") else None,
    )


def conversation_id(state: State) -> uuid.UUID:
    return uuid.UUID(state["conversation_id"])


async def finish(
    s, cid: uuid.UUID, upto_seq: int | None, status: str | None = None, **fields: Any
) -> None:
    """Mark the brand messages up to `upto_seq` as processed and set the conversation status."""
    conv = await lock_conversation(s, cid)
    if upto_seq is not None:
        conv.last_processed_seq = max(conv.last_processed_seq, upto_seq)
    if status:
        conv.status = status
    for k, v in fields.items():
        setattr(conv, k, v)
    await s.flush()


def without_fees(terms: Terms) -> Terms:
    """The brand's terms with every money amount removed (the scope and dates stay)."""
    return terms.model_copy(
        update={
            "content_fee": None,
            "usage": terms.usage.model_copy(update={"fee": None}),
            "exclusivity": terms.exclusivity.model_copy(update={"fee": None}),
        }
    )


def per_piece_to_total(terms: Terms) -> Terms:
    """The brand priced each piece: the content fee is that price times the number of pieces.
    Computed here, in code, from a figure the brand wrote (already grounded)."""
    pieces = sum(line.quantity for line in terms.lines)
    if terms.content_fee is None or pieces <= 1:
        return terms
    return terms.model_copy(update={"content_fee": terms.content_fee * pieces})


def numbers_in(text: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for m in re.finditer(r"(\d[\d.,]*\d|\d)(\s?[kK]\b)?", text):
        v = parse_amount(m.group(1), bool(m.group(2)))
        if v is not None:
            out.add(v)
    return out


def ground(terms: Terms, brand_texts: list[str]) -> Terms:
    """A money amount the brand never wrote is dropped (the model must not invent budgets).
    Amounts written in another currency do not count as written."""
    said: set[Decimal] = set()
    for t in brand_texts:
        said |= numbers_in(FOREIGN_AMOUNT.sub(" ", t))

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


def proposal_for(terms: Terms | None, ctx) -> dict[str, Any] | None:
    """Escalate with exact terms only when they are approvable (not blocked, fully decided)."""
    if terms is None or not approvable(terms, ctx.profile, ctx.commitments, ctx.today):
        return None
    return terms.model_dump(mode="json")


def language_of(u_lang: str | None) -> str:
    return u_lang if u_lang in ("es", "pt") else "en"


def last_brand_words(ctx) -> str:
    return ctx.unprocessed[-1].content if ctx.unprocessed else ""
