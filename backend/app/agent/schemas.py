"""Shapes exchanged with the model. Deliberately free of validation constraints (the
structured-output schema must stay simple); everything is validated again in code when it is
converted into domain `Terms`."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ValidationError

from app.domain.terms import Line, Presence, Surcharge, Terms


class SurchargeDraft(BaseModel):
    status: Literal["unknown", "none", "requested"] = "unknown"
    days: int | None = None
    fee: str | None = None  # amount as text, e.g. "495.00"
    category: str | None = None  # exclusivity only


class LineDraft(BaseModel):
    key: str  # rate-card key, or a short snake_case name for something not on the card
    quantity: int = 1


class TermsDraft(BaseModel):
    """Terms as read from a brand message or proposed by the agent. Nulls mean 'not said'."""

    lines: list[LineDraft] = []
    content_fee: str | None = None
    usage: SurchargeDraft = SurchargeDraft()
    exclusivity: SurchargeDraft = SurchargeDraft()
    net_days: int | None = None
    go_live: str | None = None  # ISO date YYYY-MM-DD
    content_language: str | None = None  # language the CONTENT will be made in
    category: str | None = None  # from the category vocabulary
    is_gifting: bool | None = None
    non_standard: list[str] = []


class Quote(BaseModel):
    field: str
    quote: str  # verbatim text from the brand message that supports the field


class Understanding(BaseModel):
    intent: Literal[
        "new_offer",
        "counter",
        "accept_clean",
        "accept_conditional",
        "withdraw",
        "question",
        "smalltalk",
        "post_close_request",
        "spam",
        "nonsense",
    ]
    language: Literal["es", "en", "pt", "other"]
    refers_to_current_offer: bool = False
    terms: TermsDraft | None = None
    # ISO code of the currency the brand's amounts are in. Rate cards are in USD, so code
    # ignores any amount in another currency instead of reading "€1,200" as $1,200.
    currency: str = "USD"
    # True when the brand priced each piece ("1,200 per Reel"): content_fee is then that
    # per-piece figure, and code (never the model) multiplies it by the number of pieces.
    fee_per_deliverable: bool = False
    evidence: list[Quote] = []
    spam_reason: str | None = None
    summary: str = ""


class Grant(BaseModel):
    kind: Literal[
        "fee",
        "usage_days",
        "exclusivity_days",
        "payment_days",
        "deliverable",
        "go_live_date",
        "acceptance",
        "revisions",
        "files",
        "rights",
        "other_promise",
    ]
    value: str | None = None
    quote: str = ""


class Claims(BaseModel):
    """What a draft message promises or concedes to the brand, extracted by the verifier."""

    grants: list[Grant] = []


class Interpretation(BaseModel):
    """A creator's free-text instruction turned into exact terms."""

    understood: bool
    terms: TermsDraft | None = None
    summary: str = ""
    question: str | None = None  # what is missing, if not understood


def draft_to_terms(draft: TermsDraft) -> Terms:
    """Validated conversion. Raises ValueError on garbage (floats, negatives, bad dates)."""

    def sur(d: SurchargeDraft) -> Surcharge:
        return Surcharge(
            status=Presence(d.status),
            days=d.days,
            fee=Decimal(d.fee) if d.fee not in (None, "") else None,
            category=d.category,
        )

    try:
        return Terms(
            lines=[Line(key=x.key, quantity=max(1, x.quantity)) for x in draft.lines],
            content_fee=draft.content_fee if draft.content_fee not in (None, "") else None,
            usage=sur(draft.usage),
            exclusivity=sur(draft.exclusivity),
            net_days=draft.net_days,
            go_live=date.fromisoformat(draft.go_live) if draft.go_live else None,
            content_language=draft.content_language,
            category=draft.category,
            is_gifting=bool(draft.is_gifting),
            non_standard=draft.non_standard,
        )
    except (ValidationError, ArithmeticError, TypeError) as exc:
        raise ValueError(str(exc)) from exc


def terms_to_draft(t: Terms) -> TermsDraft:
    return TermsDraft.model_validate(
        {
            "lines": [{"key": x.key, "quantity": x.quantity} for x in t.lines],
            "content_fee": str(t.content_fee) if t.content_fee is not None else None,
            "usage": {
                "status": t.usage.status.value,
                "days": t.usage.days,
                "fee": str(t.usage.fee) if t.usage.fee is not None else None,
            },
            "exclusivity": {
                "status": t.exclusivity.status.value,
                "days": t.exclusivity.days,
                "fee": str(t.exclusivity.fee) if t.exclusivity.fee is not None else None,
                "category": t.exclusivity.category,
            },
            "net_days": t.net_days,
            "go_live": t.go_live.isoformat() if t.go_live else None,
            "content_language": t.content_language,
            "category": t.category,
            "is_gifting": t.is_gifting,
            "non_standard": t.non_standard,
        }
    )
