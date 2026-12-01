"""Inbox ordering. Deterministic, explainable, no LLM (the model only classifies).

Buckets, top to bottom:
  attention  the creator has to decide something (always first)
  active     a real negotiation, ordered by score
  done       closed or lost
  filtered   spam and declined-by-rule: shown separately, never mixed with what matters

Score for an active conversation = estimated value / 10 + 25 per known fact (scope, fee,
date, category) + 1 per hour waiting for us (capped at 72). The reason string says why a
conversation is where it is, in the UI.
"""

from dataclasses import dataclass
from decimal import Decimal

ACTIVE = {"new", "qualifying", "negotiating", "awaiting_brand"}
FILTERED = {"spam", "declined"}


@dataclass(frozen=True)
class Placement:
    bucket: str  # attention | active | done | filtered
    score: Decimal
    reason: str


def place(
    *,
    status: str,
    pending_escalation: bool,
    estimated_value: Decimal,
    known_facts: int,
    hours_waiting: float,
    filtered_reason: str | None = None,
) -> Placement:
    value = f"${estimated_value:,.0f}"
    if pending_escalation or status == "awaiting_creator":
        return Placement(
            "attention", Decimal(1000) + estimated_value / 10, f"Needs your decision · est. {value}"
        )
    if status in FILTERED:
        return Placement("filtered", Decimal(0), filtered_reason or status)
    if status == "closed":
        return Placement("done", Decimal(5), "Deal closed")
    if status == "lost":
        return Placement("done", Decimal(1), "The brand walked away")
    score = estimated_value / 10 + 25 * known_facts + Decimal(min(hours_waiting, 72))
    detail = {
        "awaiting_brand": "waiting on the brand",
        "negotiating": "negotiating",
    }.get(status, "being qualified")
    return Placement("active", score, f"Real offer · est. {value} · {detail}")
