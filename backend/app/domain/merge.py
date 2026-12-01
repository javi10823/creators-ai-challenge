"""Accumulating what the brand has said across messages. Pure."""

from app.domain.terms import Presence, Surcharge, Terms


def _sur(old: Surcharge, new: Surcharge) -> Surcharge:
    return old if new.status == Presence.UNKNOWN else new


def merge_brand_terms(prev: Terms | None, new: Terms) -> Terms:
    """Fields the new message leaves unknown keep their previous value; anything it states
    replaces the old value. `non_standard` accumulates."""
    if prev is None:
        return new
    return Terms(
        lines=new.lines or prev.lines,
        content_fee=new.content_fee if new.content_fee is not None else prev.content_fee,
        usage=_sur(prev.usage, new.usage),
        exclusivity=_sur(prev.exclusivity, new.exclusivity),
        net_days=new.net_days if new.net_days is not None else prev.net_days,
        go_live=new.go_live or prev.go_live,
        content_language=new.content_language or prev.content_language,
        category=new.category or prev.category,
        is_gifting=new.is_gifting or prev.is_gifting,
        non_standard=sorted(set(prev.non_standard) | set(new.non_standard)),
    )


def states_new_terms(new: Terms, offer: Terms) -> bool:
    """True if `new` (what a brand message states) asks for anything different from `offer`.
    Restating the same terms is fine; adding or changing one is a counter, not an acceptance."""

    def sur(a, b) -> bool:
        return a.status != Presence.UNKNOWN and (a.status, a.days, a.fee) != (
            b.status,
            b.days,
            b.fee,
        )

    return any(
        [
            bool(new.lines) and new.lines != offer.lines,
            new.content_fee is not None and new.content_fee != offer.content_fee,
            sur(new.usage, offer.usage),
            sur(new.exclusivity, offer.exclusivity),
            new.net_days is not None and new.net_days != offer.net_days,
            new.go_live is not None and new.go_live != offer.go_live,
            new.content_language is not None and new.content_language != offer.content_language,
            new.category is not None and new.category != offer.category,
            bool(new.non_standard),
            bool(new.is_gifting) and not offer.is_gifting,
        ]
    )
