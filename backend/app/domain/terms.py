"""Deal terms: the structured thing that actually binds the creator.

Everything the agent offers or accepts is a `Terms` object. Chat prose never binds.
Money is Decimal, normalised to 2 places, so the same terms always hash the same.
"""

import hashlib
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

CENTS = Decimal("0.01")
MAX_MONEY = Decimal("9999999999.99")  # fits NUMERIC(12,2)


def quantize(value: Decimal) -> Decimal:
    return value.quantize(CENTS, rounding=ROUND_HALF_UP)


def _strict_money(value: object) -> Decimal:
    """Money enters as text, int or Decimal. Never a float; never negative; never huge."""
    if isinstance(value, float | bool):
        raise ValueError("money must be a string or Decimal, never a float")
    try:
        d = value if isinstance(value, Decimal) else Decimal(str(value))
        if not d.is_finite():
            raise ValueError("amount must be finite")
        d = quantize(d)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("invalid amount") from exc
    if d < 0 or d > MAX_MONEY:
        raise ValueError("amount out of range")
    return Decimal("0.00") if d == 0 else d  # no "-0.00"


Money = Annotated[Decimal, BeforeValidator(_strict_money)]


def _blank_to_none(value: object) -> object:
    if isinstance(value, str):
        value = " ".join(value.split())
        return value or None
    return value


class Presence(StrEnum):
    """Three states, so "the brand said nothing" is never confused with "no"."""

    UNKNOWN = "unknown"
    NONE = "none"  # not requested, or expressly excluded: no obligation either way
    REQUESTED = "requested"


class Line(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str  # rate-card key; a key not in the card is "unpriced" and needs the creator
    quantity: int = Field(default=1, ge=1, le=1000)


class Surcharge(BaseModel):
    """Usage rights or exclusivity."""

    model_config = ConfigDict(frozen=True)

    status: Presence = Presence.UNKNOWN
    days: int | None = Field(default=None, ge=1, le=3650)
    fee: Money | None = None
    category: str | None = None  # exclusivity only: which category is locked

    @model_validator(mode="before")
    @classmethod
    def _clear_when_none(cls, data: object) -> object:
        if isinstance(data, dict) and data.get("status") in (Presence.NONE, "none"):
            return {**data, "days": None, "fee": None, "category": None}
        return data

    _blank_category = field_validator("category", mode="before")(_blank_to_none)


# Language names the model or a brand may write for a content language -> ISO code. Rules and
# cards use codes; without this, "English" and "en" were different terms (and "English" was
# "outside your languages" for a creator who works in English).
LANGUAGE_CODES = {
    "en": "en",
    "english": "en",
    "inglés": "en",
    "ingles": "en",
    "inglês": "en",
    "es": "es",
    "spanish": "es",
    "español": "es",
    "espanol": "es",
    "castellano": "es",
    "espanhol": "es",
    "pt": "pt",
    "portuguese": "pt",
    "portugués": "pt",
    "portugues": "pt",
    "português": "pt",
}


def language_code(value: str | None) -> str | None:
    """'English' -> 'en'. An unknown language is kept as written (and fails closed in policy)."""
    if value is None:
        return None
    return LANGUAGE_CODES.get(value.strip().casefold(), value.strip())


class Terms(BaseModel):
    """Immutable, collections included (tuples): to change terms you build new terms and get
    a new hash. JSON still carries arrays, so stored terms and hashes are unchanged."""

    model_config = ConfigDict(frozen=True)

    lines: tuple[Line, ...] = ()
    content_fee: Money | None = None
    usage: Surcharge = Surcharge()
    exclusivity: Surcharge = Surcharge()
    net_days: int | None = Field(default=None, ge=0, le=365)
    go_live: date | None = None
    content_language: str | None = None
    category: str | None = None  # the brand's category (see domain/categories.py)
    is_gifting: bool = False  # product only, no fee
    # Anything the brand asked for outside the standard terms (perpetual use, raw files,
    # unlimited revisions...). Blocks closing until the creator rules on it.
    non_standard: tuple[str, ...] = ()

    _blank_strings = field_validator("category", "content_language", mode="before")(_blank_to_none)

    @field_validator("content_language")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        return language_code(value)

    @field_validator("lines")
    @classmethod
    def _merge_lines(cls, lines: tuple[Line, ...]) -> tuple[Line, ...]:
        merged: dict[str, int] = {}
        for line in lines:
            merged[line.key] = merged.get(line.key, 0) + line.quantity
        return tuple(Line(key=k, quantity=merged[k]) for k in sorted(merged))

    @field_validator("non_standard")
    @classmethod
    def _sort_unique(cls, items: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted({i.strip() for i in items if i.strip()}))

    # --- derived (never stored separately) -------------------------------------
    def total(self) -> Decimal | None:
        """Sum of the displayed money lines. None while the content fee is unknown."""
        if self.content_fee is None:
            return None
        usage = self.usage.fee if self.usage.status == Presence.REQUESTED else None
        excl = self.exclusivity.fee if self.exclusivity.status == Presence.REQUESTED else None
        return self.content_fee + (usage or Decimal("0.00")) + (excl or Decimal("0.00"))


def canonical_json(terms: Terms) -> str:
    return json.dumps(terms.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


def terms_hash(terms: Terms) -> str:
    """Identity of an exact set of terms. Approvals are bound to this."""
    return hashlib.sha256(canonical_json(terms).encode()).hexdigest()


def missing_for_commit(
    terms: Terms, *, closing: bool = False, need_go_live: bool = False
) -> list[str]:
    """Fields that must be known before an offer or agreement can exist. The go-live date is
    needed to CLOSE (an agreement must say when), and earlier only when a rule depends on it
    (a minimum lead time); a priced offer without a date is still a real, checked offer."""
    missing: list[str] = []
    if not terms.lines:
        missing.append("lines")
    if terms.content_fee is None:
        missing.append("content_fee")
    for name, s in (("usage", terms.usage), ("exclusivity", terms.exclusivity)):
        if s.status == Presence.UNKNOWN:
            missing.append(f"{name}.status")
        elif s.status == Presence.REQUESTED:
            if s.days is None:
                missing.append(f"{name}.days")
            if s.fee is None:
                missing.append(f"{name}.fee")
    if terms.exclusivity.status == Presence.REQUESTED and not terms.exclusivity.category:
        missing.append("exclusivity.category")
    if terms.net_days is None:
        missing.append("net_days")
    if terms.go_live is None and (closing or need_go_live):
        missing.append("go_live")
    if terms.content_language is None:
        missing.append("content_language")
    if terms.category is None:
        missing.append("category")
    return missing
