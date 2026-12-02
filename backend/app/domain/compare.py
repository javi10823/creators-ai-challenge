"""Comparing two sets of terms from the creator's point of view. Pure."""

from decimal import Decimal

from app.domain.terms import Presence, Surcharge, Terms

ZERO = Decimal("0.00")


def _days(s: Surcharge, unknown_is_none: bool = False) -> int | None:
    """Obligation in days: 0 when absent, None when requested but not specified. For the
    brand's own terms, a thing it never mentioned is a thing it is not asking for."""
    if s.status == Presence.NONE or (unknown_is_none and s.status == Presence.UNKNOWN):
        return 0
    if s.status == Presence.REQUESTED:
        return s.days
    return None


def _money(terms: Terms) -> Decimal | None:
    return terms.total()


def brand_is_strictly_better(brand: Terms, ours: Terms) -> bool:
    """True when the brand's own terms are better for the creator than `ours` on at least
    one dimension and worse on none. Countering with `ours` would be a step backwards.

    Only comparable when the scope (the deliverables) is identical. Unknown fields on the
    brand side (e.g. payment terms they never mentioned) do not block the comparison.
    """
    if [(line.key, line.quantity) for line in brand.lines] != [
        (line.key, line.quantity) for line in ours.lines
    ]:
        return False
    b_money, o_money = _money(brand), _money(ours)
    b_usage, o_usage = _days(brand.usage, True), _days(ours.usage)
    b_excl, o_excl = _days(brand.exclusivity, True), _days(ours.exclusivity)
    if b_money is None or o_money is None or b_usage is None or b_excl is None:
        return False
    if o_usage is None or o_excl is None:
        return False

    better = worse = False
    for b, o, higher_is_better in (
        (b_money, o_money, True),
        (Decimal(b_usage), Decimal(o_usage), False),
        (Decimal(b_excl), Decimal(o_excl), False),
    ):
        if b == o:
            continue
        if (b > o) == higher_is_better:
            better = True
        else:
            worse = True
    if brand.net_days is not None and ours.net_days is not None and brand.net_days != ours.net_days:
        if brand.net_days < ours.net_days:
            better = True
        else:
            worse = True
    return better and not worse
