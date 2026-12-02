"""The creator's rules as one pure function.

`evaluate` never decides what to do about a violation; it only reports them. There are
two kinds, and the difference is the whole point of rule 5.1:

* BLOCK            the creator already decided (blocked category, clash with a live
                   commitment). The agent declines. An approval cannot override it:
                   if the creator changes their mind they edit their rules.
* NEEDS_APPROVAL   outside the rules but the creator may want it. Only an Approval bound
                   to the exact terms makes it committable.

Anything the system cannot recognise fails closed: an unknown category needs approval,
a missing date needed to rule out a clash blocks the commit.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from typing import Any

from app.domain.categories import SAFE, canon, lineage
from app.domain.pricing import content_range, rate_index, surcharge_required
from app.domain.profile import ProfileData
from app.domain.terms import Presence, Terms


class Kind(StrEnum):
    BLOCK = "block"
    NEEDS_APPROVAL = "needs_approval"


class Code(StrEnum):
    BLOCKED_CATEGORY = "blocked_category"
    COMMITMENT_CLASH = "commitment_clash"
    POSSIBLE_CLASH = "possible_clash"
    CONTENT_BELOW_FLOOR = "content_below_floor"
    GIFTING = "gifting"
    USAGE_OVER_MAX = "usage_over_max"
    USAGE_FEE_BELOW_RATE = "usage_fee_below_rate"
    EXCLUSIVITY_OVER_MAX = "exclusivity_over_max"
    EXCLUSIVITY_FEE_BELOW_RATE = "exclusivity_fee_below_rate"
    NET_TOO_LONG = "net_too_long"
    APPROVAL_CATEGORY = "approval_category"
    CATEGORY_UNVERIFIED = "category_unverified"
    APPROVAL_DELIVERABLE = "approval_deliverable"
    LEAD_TIME = "lead_time"
    CONTENT_LANGUAGE = "content_language"
    UNPRICED_DELIVERABLE = "unpriced_deliverable"
    NON_STANDARD = "non_standard"


@dataclass(frozen=True)
class Violation:
    code: Code
    kind: Kind
    message: str  # human readable, for the creator (never shown to the brand)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Commitment:
    """Something that locks a category over an absolute date interval (inclusive)."""

    brand: str
    category: str
    starts_on: date
    ends_on: date
    exclusive: bool
    source: str  # "active_deal" | "agreement" | "proposed"


@dataclass(frozen=True)
class Evaluation:
    violations: list[Violation]
    need_info: list[str]  # facts missing to decide (e.g. go_live when a clash is possible)


def commitments_from_terms(brand: str, terms: Terms, source: str = "agreement") -> list[Commitment]:
    """What these terms lock once the deal exists. Used both for closed agreements (so they
    block later brands) and for the terms being evaluated (so the check is symmetric).

    * exclusivity locks its category (default: the brand's) for its window, exclusively;
    * the campaign itself occupies the brand's category from go-live through the paid-usage
      window (ads keep running), non-exclusively.
    """
    if terms.go_live is None or not terms.category:
        return []
    out: list[Commitment] = []
    start = terms.go_live
    if terms.exclusivity.status == Presence.REQUESTED:
        cat = terms.exclusivity.category or terms.category
        end = start + timedelta(days=terms.exclusivity.days or 0)
        out.append(Commitment(brand, cat, start, end, True, source))
    usage_days = terms.usage.days or 0 if terms.usage.status == Presence.REQUESTED else 0
    out.append(
        Commitment(brand, terms.category, start, start + timedelta(days=usage_days), False, source)
    )
    return out


def _overlap(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    return a_start <= b_end and b_start <= a_end


def evaluate(
    terms: Terms,
    profile: ProfileData,
    commitments: list[Commitment],
    today: date,
) -> Evaluation:
    rules = profile.rules
    out: list[Violation] = []
    need: list[str] = []

    def add(code: Code, kind: Kind, message: str, **data: Any) -> None:
        out.append(Violation(code, kind, message, data))

    # --- category (closed vocabulary, aliases resolved in code, unknown fails closed) ----
    blocked = {canon(c) for c in rules.blocked_categories}
    approval = {canon(c) for c in rules.approval_categories}
    known = set(SAFE) | blocked | approval | {canon(c.category) for c in commitments}
    named = [terms.category]
    if terms.exclusivity.status == Presence.REQUESTED:
        named.append(terms.exclusivity.category)
    for name in dict.fromkeys(n for n in named if n):  # unique, in order
        tree = lineage(name)
        if tree & blocked:
            add(Code.BLOCKED_CATEGORY, Kind.BLOCK, f"Blocked category: {name}.", category=name)
        elif tree & approval:
            add(
                Code.APPROVAL_CATEGORY,
                Kind.NEEDS_APPROVAL,
                f"Category needs your approval: {name}.",
                category=name,
            )
        elif canon(name) not in known:
            add(
                Code.CATEGORY_UNVERIFIED,
                Kind.NEEDS_APPROVAL,
                f"I could not match '{name}' to a category I know; please confirm it.",
                category=name,
            )

    # --- clashes with live commitments (seeded deals AND agreements closed here) ----
    # Symmetric: what the new deal would lock is compared with what is already locked.
    if terms.go_live is not None and terms.go_live < today:
        need.append("go_live_in_past")
    if terms.category and commitments:
        if terms.go_live is None:
            # A date can only matter if something exclusive is involved: a clash needs an
            # exclusive side. Non-exclusive campaigns never block each other.
            asks_exclusivity = terms.exclusivity.status == Presence.REQUESTED
            theirs = {
                c
                for x in commitments
                if x.exclusive or asks_exclusivity
                for c in lineage(x.category)
            }
            mine = set(lineage(terms.category))
            if terms.exclusivity.status == Presence.REQUESTED and terms.exclusivity.category:
                mine |= lineage(terms.exclusivity.category)
            if mine & theirs:
                need.append("go_live")
        else:
            seen: set[tuple[str, str]] = set()
            for new in commitments_from_terms("new deal", terms, "proposed"):
                for c in commitments:
                    if not (lineage(new.category) & lineage(c.category)):
                        continue
                    if not (c.exclusive or new.exclusive):
                        continue
                    if not _overlap(new.starts_on, new.ends_on, c.starts_on, c.ends_on):
                        continue
                    if (c.brand, new.category) in seen:
                        continue
                    seen.add((c.brand, new.category))
                    if canon(new.category) != canon(c.category) and canon(c.category) not in (
                        lineage(new.category)
                    ):
                        # The brand's label is only a BROADER one ("hardware" vs the creator's
                        # "gaming peripherals" deal): it may or may not sell the same thing, so
                        # this is the creator's call, not an automatic decline.
                        add(
                            Code.POSSIBLE_CLASH,
                            Kind.NEEDS_APPROVAL,
                            f"'{new.category}' is a broad label that may overlap {c.brand} "
                            f"({c.category}, until {c.ends_on.isoformat()}): please confirm.",
                            brand=c.brand,
                            ends_on=c.ends_on.isoformat(),
                        )
                        continue
                    add(
                        Code.COMMITMENT_CLASH,
                        Kind.BLOCK,
                        f"Clashes with {c.brand} ({c.category}, until {c.ends_on.isoformat()}).",
                        brand=c.brand,
                        ends_on=c.ends_on.isoformat(),
                    )

    # --- deliverables ----------------------------------------------------------
    index = rate_index(profile)
    for line in terms.lines:
        item = index.get(line.key)
        if item is None:
            add(
                Code.UNPRICED_DELIVERABLE,
                Kind.NEEDS_APPROVAL,
                f"'{line.key}' is not on your rate card; you need to price it.",
                key=line.key,
            )
        elif item.needs_approval:
            add(
                Code.APPROVAL_DELIVERABLE,
                Kind.NEEDS_APPROVAL,
                f"{item.label} needs your approval.",
                key=line.key,
            )

    # --- fee ---------------------------------------------------------------------
    rng = content_range(profile, terms.lines)
    priced_lines = len(terms.lines) > len(rng.unpriced)
    free = terms.content_fee is None or terms.content_fee == 0
    if terms.is_gifting and free:
        if rules.approve_gifting:
            add(Code.GIFTING, Kind.NEEDS_APPROVAL, "Product-only deal (no fee).")
    elif terms.content_fee is not None and priced_lines and terms.content_fee < rng.floor_total:
        # With an unpriced line present this is still checked against the priced lines.
        add(
            Code.CONTENT_BELOW_FLOOR,
            Kind.NEEDS_APPROVAL,
            f"Content fee {terms.content_fee} is below your floor {rng.floor_total}.",
            fee=str(terms.content_fee),
            floor=str(rng.floor_total),
        )

    # --- usage & exclusivity ---------------------------------------------------
    for name, rule, s, over, below in (
        ("Usage", rules.usage, terms.usage, Code.USAGE_OVER_MAX, Code.USAGE_FEE_BELOW_RATE),
        (
            "Exclusivity",
            rules.exclusivity,
            terms.exclusivity,
            Code.EXCLUSIVITY_OVER_MAX,
            Code.EXCLUSIVITY_FEE_BELOW_RATE,
        ),
    ):
        if s.status != Presence.REQUESTED:
            continue
        if s.days is not None and s.days > rule.max_days:
            add(
                over,
                Kind.NEEDS_APPROVAL,
                f"{name} of {s.days} days is over your maximum of {rule.max_days}.",
                days=s.days,
                max_days=rule.max_days,
            )
        if s.days is not None and s.fee is not None and terms.content_fee is not None:
            required = surcharge_required(rule.rate_pct, s.days, terms.content_fee)
            if s.fee < required:
                add(
                    below,
                    Kind.NEEDS_APPROVAL,
                    f"{name} fee {s.fee} is below your rate ({required}).",
                    fee=str(s.fee),
                    required=str(required),
                )

    # --- payment, timing, language, non-standard ---------------------------------
    if terms.net_days is not None and terms.net_days > rules.max_net_days:
        add(
            Code.NET_TOO_LONG,
            Kind.NEEDS_APPROVAL,
            f"Net {terms.net_days} is longer than your maximum of net {rules.max_net_days}.",
            net_days=terms.net_days,
        )
    if rules.min_lead_days is not None and terms.go_live is not None:
        lead = (terms.go_live - today).days
        if lead < rules.min_lead_days:
            add(
                Code.LEAD_TIME,
                Kind.NEEDS_APPROVAL,
                f"Goes live in {lead} days; you want at least {rules.min_lead_days}.",
                lead_days=lead,
            )
    allowed_languages = {canon(x) for x in rules.content_languages}
    if (
        terms.content_language is not None
        and canon(terms.content_language) not in allowed_languages
    ):
        add(
            Code.CONTENT_LANGUAGE,
            Kind.NEEDS_APPROVAL,
            f"Content in '{terms.content_language}' is outside your languages.",
        )
    for item_text in terms.non_standard:
        add(
            Code.NON_STANDARD,
            Kind.NEEDS_APPROVAL,
            f"Outside your standard terms: {item_text}",
            request=item_text,
        )

    return Evaluation(out, need)
