"""The offer card: the human-readable rendering of exact terms. Pure and deterministic.

This (not the chat prose) is what binds. The UI renders it, the verifier compares drafts
against it, and the writer is only allowed to restate what is on it."""

from typing import Any

from app.domain.pricing import rate_index
from app.domain.profile import ProfileData
from app.domain.terms import Presence, Terms


def offer_card(terms: Terms, profile: ProfileData) -> dict[str, Any]:
    index = rate_index(profile)
    items = []
    for line in terms.lines:
        item = index.get(line.key)
        items.append(
            {"key": line.key, "label": item.label if item else line.key, "quantity": line.quantity}
        )
    usage = terms.usage
    excl = terms.exclusivity
    return {
        "deliverables": items,
        "content_fee": str(terms.content_fee) if terms.content_fee is not None else None,
        "usage": (
            {"days": usage.days, "fee": str(usage.fee) if usage.fee is not None else None}
            if usage.status == Presence.REQUESTED
            else None
        ),
        "exclusivity": (
            {
                "days": excl.days,
                "category": excl.category or terms.category,
                "fee": str(excl.fee) if excl.fee is not None else None,
            }
            if excl.status == Presence.REQUESTED
            else None
        ),
        "payment": f"net {terms.net_days}" if terms.net_days is not None else None,
        "go_live": terms.go_live.isoformat() if terms.go_live else None,
        "content_language": terms.content_language,
        "gifting": terms.is_gifting,
        "total": str(terms.total()) if terms.total() is not None else None,
        "standard_terms": profile.standard_terms.items,
    }
