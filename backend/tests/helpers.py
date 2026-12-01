from datetime import date
from decimal import Decimal

from app.domain.terms import Line, Presence, Surcharge, Terms

D = Decimal


def lucia_terms(**overrides) -> Terms:
    """A fully specified, rule-compliant offer for Lucía (one Reel, list price, organic only)."""
    base = dict(
        lines=[Line(key="ig_reel")],
        content_fee=D("1200"),
        usage=Surcharge(status=Presence.NONE),
        exclusivity=Surcharge(status=Presence.NONE),
        net_days=30,
        go_live=date(2027, 2, 1),
        content_language="es",
        category="skincare",
    )
    base.update(overrides)
    return Terms(**base)


def tomas_terms(**overrides) -> Terms:
    base = dict(
        lines=[Line(key="yt_integration")],
        content_fee=D("3500"),
        usage=Surcharge(status=Presence.NONE),
        exclusivity=Surcharge(status=Presence.NONE),
        net_days=45,
        go_live=date(2027, 2, 1),
        content_language="es",
        category="software",
    )
    base.update(overrides)
    return Terms(**base)


def usage(days: int, fee: str | None = None) -> Surcharge:
    return Surcharge(status=Presence.REQUESTED, days=days, fee=D(fee) if fee else None)


def exclusivity(days: int, fee: str | None = None, category: str = "skincare") -> Surcharge:
    return Surcharge(
        status=Presence.REQUESTED,
        days=days,
        fee=D(fee) if fee else None,
        category=category,
    )
