"""Pricing. Pure functions, Decimal only. The LLM never does any of this arithmetic.

Formulas (documented in DECISIONS.md):
  content range  = sum(list_price * qty) .. sum(floor * qty), per rate-card line
  surcharge      = content_fee * rate_pct / 100 * ceil(days / 30)     (usage, exclusivity)
  total          = content_fee + usage_fee + exclusivity_fee          (sum of shown lines)
  bundle         = list total * (1 - discount%) when units >= min_deliverables, never below floor
Surcharges are simple (not compounding) and added, not multiplied together.
"""

from dataclasses import dataclass
from decimal import Decimal

from app.domain.profile import ProfileData, RateItem
from app.domain.terms import Line, Presence, Terms, quantize

DAYS_PER_BLOCK = 30
ZERO = Decimal("0.00")


def blocks(days: int) -> int:
    """30-day blocks, rounded up: 31 days is two blocks (conservative for the creator)."""
    return -(-days // DAYS_PER_BLOCK)


def surcharge_required(rate_pct: Decimal, days: int, content_fee: Decimal) -> Decimal:
    return quantize(content_fee * rate_pct / Decimal(100) * blocks(days))


def rate_index(profile: ProfileData) -> dict[str, RateItem]:
    return {item.key: item for item in profile.rate_card}


@dataclass(frozen=True)
class ContentRange:
    list_total: Decimal
    floor_total: Decimal
    unpriced: list[str]  # line keys that are not on the rate card


def content_range(profile: ProfileData, lines: list[Line]) -> ContentRange:
    index = rate_index(profile)
    list_total = floor_total = ZERO
    unpriced: list[str] = []
    for line in lines:
        item = index.get(line.key)
        if item is None:
            unpriced.append(line.key)
            continue
        list_total += item.list_price * line.quantity
        floor_total += item.floor * line.quantity
    return ContentRange(quantize(list_total), quantize(floor_total), unpriced)


def deliverable_units(lines: list[Line]) -> int:
    """A "set of 3 stories" is one rate-card unit, so it counts once."""
    return sum(line.quantity for line in lines)


def bundle_fee(profile: ProfileData, lines: list[Line]) -> Decimal | None:
    """Content fee with the maximum bundle discount, or None if it does not apply.

    The discount is a lever the agent can offer; it can never push the fee below the floor.
    """
    rule = profile.rules.bundle
    if rule is None or deliverable_units(lines) < rule.min_deliverables:
        return None
    rng = content_range(profile, lines)
    if rng.unpriced:
        return None
    discounted = quantize(rng.list_total * (Decimal(100) - rule.max_discount_pct) / Decimal(100))
    return max(discounted, rng.floor_total)


@dataclass(frozen=True)
class Quote:
    content_fee: Decimal
    usage_fee: Decimal
    exclusivity_fee: Decimal
    total: Decimal
    list_content: Decimal
    floor_content: Decimal
    required_usage_fee: Decimal
    required_exclusivity_fee: Decimal
    minimum_total: Decimal  # floor content + surcharges on the floor: the lowest acceptable
    unpriced: list[str]


def quote(terms: Terms, profile: ProfileData) -> Quote:
    """Price terms using the rate card. Uses terms.content_fee, or the list total if unset."""
    rng = content_range(profile, terms.lines)
    content_fee = terms.content_fee if terms.content_fee is not None else rng.list_total
    rules = profile.rules

    def required(rule, s, base: Decimal) -> Decimal:
        if s.status != Presence.REQUESTED or s.days is None:
            return ZERO
        return surcharge_required(rule.rate_pct, s.days, base)

    req_usage = required(rules.usage, terms.usage, content_fee)
    req_excl = required(rules.exclusivity, terms.exclusivity, content_fee)
    usage_fee = terms.usage.fee if terms.usage.fee is not None else req_usage
    excl_fee = terms.exclusivity.fee if terms.exclusivity.fee is not None else req_excl
    if terms.usage.status != Presence.REQUESTED:
        usage_fee = ZERO
    if terms.exclusivity.status != Presence.REQUESTED:
        excl_fee = ZERO
    minimum = (
        rng.floor_total
        + required(rules.usage, terms.usage, rng.floor_total)
        + required(rules.exclusivity, terms.exclusivity, rng.floor_total)
    )
    return Quote(
        content_fee=quantize(content_fee),
        usage_fee=quantize(usage_fee),
        exclusivity_fee=quantize(excl_fee),
        total=quantize(content_fee + usage_fee + excl_fee),
        list_content=rng.list_total,
        floor_content=rng.floor_total,
        required_usage_fee=req_usage,
        required_exclusivity_fee=req_excl,
        minimum_total=quantize(minimum),
        unpriced=rng.unpriced,
    )


def fill_surcharges(terms: Terms, profile: ProfileData) -> Terms:
    """Fill missing usage/exclusivity fees with the rate-card amount. Never lowers a fee
    someone already set (a lower one is a violation that needs the creator's approval)."""
    if terms.content_fee is None:
        return terms
    q = quote(terms, profile)
    usage, excl = terms.usage, terms.exclusivity
    if usage.status == Presence.REQUESTED and usage.fee is None:
        usage = usage.model_copy(update={"fee": q.required_usage_fee})
    if excl.status == Presence.REQUESTED and excl.fee is None:
        excl = excl.model_copy(update={"fee": q.required_exclusivity_fee})
    return terms.model_copy(update={"usage": usage, "exclusivity": excl})
