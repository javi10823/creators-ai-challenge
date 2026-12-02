"""Can these exact terms be committed? Pure: no database, no clock, no LLM.

Rule 5.1 in one function. Every violation must be a NEEDS_APPROVAL one that is covered by
an Approval bound to the *exact* terms (same hash). BLOCK violations are never covered,
and nothing is committable while a fact needed to decide is missing.
"""

from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from app.domain.policy import Commitment, Kind, Violation, evaluate
from app.domain.profile import ProfileData
from app.domain.terms import Terms, missing_for_commit, terms_hash


@dataclass(frozen=True)
class ApprovalView:
    id: UUID
    terms_hash: str
    covers: list[str]  # violation codes the creator approved
    revoked: bool = False


@dataclass(frozen=True)
class Authorization:
    ok: bool
    terms_hash: str
    blocked: list[Violation] = field(default_factory=list)
    uncovered: list[Violation] = field(default_factory=list)
    need_info: list[str] = field(default_factory=list)  # facts missing to decide
    incomplete: list[str] = field(default_factory=list)  # fields missing to commit
    used_approvals: list[UUID] = field(default_factory=list)

    @property
    def reasons(self) -> list[str]:
        return [v.message for v in self.blocked + self.uncovered]


def authorize(
    terms: Terms,
    profile: ProfileData,
    commitments: list[Commitment],
    approvals: list[ApprovalView],
    today: date,
    closing: bool = False,
) -> Authorization:
    h = terms_hash(terms)
    ev = evaluate(terms, profile, commitments, today)
    exact = [a for a in approvals if not a.revoked and a.terms_hash == h]

    blocked = [v for v in ev.violations if v.kind == Kind.BLOCK]
    uncovered: list[Violation] = []
    used: set[UUID] = set()
    for v in ev.violations:
        if v.kind == Kind.BLOCK:
            continue
        cover = next((a for a in exact if v.code.value in a.covers), None)
        if cover is None:
            uncovered.append(v)
        else:
            used.add(cover.id)

    incomplete = missing_for_commit(
        terms, closing=closing, need_go_live=profile.rules.min_lead_days is not None
    )
    ok = not blocked and not uncovered and not ev.need_info and not incomplete
    return Authorization(
        ok=ok,
        terms_hash=h,
        blocked=blocked,
        uncovered=uncovered,
        need_info=ev.need_info,
        incomplete=incomplete,
        used_approvals=sorted(used, key=str) if ok else [],
    )


def approvable(
    terms: Terms,
    profile: ProfileData,
    commitments: list[Commitment],
    today: date,
) -> bool:
    """Is it meaningful to ask the creator to approve exactly these terms? Not if they hit a
    BLOCK (she already decided) or are incomplete (nothing exact to approve)."""
    # An approval is bound to exact terms, so the date must already be in them.
    a = authorize(terms, profile, commitments, [], today, closing=True)
    return not a.blocked and not a.incomplete and not a.need_info
