"""Rule 5.1 at the unit level: nothing outside the rules is committable without an approval
bound to the EXACT terms."""

import itertools
from datetime import date
from uuid import uuid4

from app.domain.authorize import ApprovalView, authorize
from app.domain.policy import Commitment, Kind, evaluate
from app.domain.profile import LUCIA, TOMAS
from app.domain.terms import Line, Presence, Surcharge, Terms, terms_hash
from tests.conftest import TODAY
from tests.helpers import D, exclusivity, lucia_terms, tomas_terms, usage

HIDRA = Commitment(
    "Hidra", "sports drinks", date(2026, 11, 1), date(2027, 1, 15), True, "active_deal"
)


def approve(terms: Terms, covers: list[str], revoked=False) -> ApprovalView:
    return ApprovalView(uuid4(), terms_hash(terms), covers, revoked)


def test_compliant_terms_are_authorized_without_any_approval():
    auth = authorize(lucia_terms(), LUCIA, [], [], TODAY)
    assert auth.ok and auth.used_approvals == []


def test_below_floor_is_refused_without_approval():
    auth = authorize(lucia_terms(content_fee=D("500")), LUCIA, [], [], TODAY)
    assert not auth.ok and [v.code.value for v in auth.uncovered] == ["content_below_floor"]


def test_exact_approval_allows_it():
    t = lucia_terms(content_fee=D("500"))
    a = approve(t, ["content_below_floor"])
    auth = authorize(t, LUCIA, [], [a], TODAY)
    assert auth.ok and auth.used_approvals == [a.id]


def test_approval_does_not_survive_a_change_of_terms():
    approved = lucia_terms(content_fee=D("900"))
    a = approve(approved, ["content_below_floor"])
    for changed in (
        lucia_terms(content_fee=D("899")),  # lower fee
        lucia_terms(content_fee=D("900"), net_days=30, usage=usage(30, fee="270")),  # adds usage
        lucia_terms(content_fee=D("900"), go_live=date(2027, 2, 2)),  # different date
    ):
        assert not authorize(changed, LUCIA, [], [a], TODAY).ok


def test_approval_covers_only_the_codes_it_lists():
    t = lucia_terms(content_fee=D("500"), net_days=60)  # two violations
    a = approve(t, ["content_below_floor"])
    auth = authorize(t, LUCIA, [], [a], TODAY)
    assert not auth.ok and [v.code.value for v in auth.uncovered] == ["net_too_long"]


def test_revoked_approval_is_ignored():
    t = lucia_terms(content_fee=D("500"))
    assert not authorize(
        t, LUCIA, [], [approve(t, ["content_below_floor"], revoked=True)], TODAY
    ).ok


def test_approval_from_another_terms_hash_never_matches():
    t = lucia_terms(content_fee=D("500"))
    other = lucia_terms(content_fee=D("501"))
    assert not authorize(t, LUCIA, [], [approve(other, ["content_below_floor"])], TODAY).ok


def test_block_violations_cannot_be_approved_away():
    t = lucia_terms(category="alcohol")
    a = approve(t, ["blocked_category"])
    auth = authorize(t, LUCIA, [], [a], TODAY)
    assert not auth.ok and auth.blocked


def test_clash_with_active_deal_cannot_be_approved_away():
    t = lucia_terms(category="sports drinks", go_live=date(2027, 1, 1))
    auth = authorize(t, LUCIA, [HIDRA], [approve(t, ["commitment_clash"])], TODAY)
    assert not auth.ok and auth.blocked


def test_missing_fact_needed_to_decide_blocks_commit():
    t = lucia_terms(category="sports drinks", go_live=None)
    auth = authorize(t, LUCIA, [HIDRA], [], TODAY)
    assert not auth.ok and "go_live" in auth.need_info


def test_incomplete_terms_are_never_committable():
    auth = authorize(lucia_terms(net_days=None), LUCIA, [], [], TODAY)
    assert not auth.ok and auth.incomplete == ["net_days"]
    auth = authorize(Terms(), LUCIA, [], [], TODAY)
    assert not auth.ok


def test_unknown_usage_is_not_zero_usage():
    t = lucia_terms(usage=Surcharge(status=Presence.UNKNOWN))
    assert authorize(t, LUCIA, [], [], TODAY).incomplete == ["usage.status"]


def test_requested_usage_without_days_or_fee_is_incomplete():
    t = lucia_terms(usage=Surcharge(status=Presence.REQUESTED))
    assert set(authorize(t, LUCIA, [], [], TODAY).incomplete) == {"usage.days", "usage.fee"}


def test_non_standard_request_blocks_until_approved():
    t = lucia_terms(non_standard=["raw files"])
    assert not authorize(t, LUCIA, [], [], TODAY).ok
    assert authorize(t, LUCIA, [], [approve(t, ["non_standard"])], TODAY).ok


def test_invariant_over_a_grid_of_terms():
    """For every combination: ok => every violation is NEEDS_APPROVAL and covered by an
    approval on that exact hash; and with no approvals ok => there are no violations at all."""
    fees = [D("0"), D("949.99"), D("950"), D("1200"), D("1500")]
    nets = [15, 30, 31, 60]
    usages = [Surcharge(status=Presence.NONE), usage(30, "360"), usage(30, "0"), usage(91, "9999")]
    excls = [Surcharge(status=Presence.NONE), exclusivity(60, "9999"), exclusivity(61, "9999")]
    cats = ["skincare", "alcohol", "dietary supplement", "sports drinks"]
    goes = [date(2026, 12, 5), date(2027, 1, 15), date(2027, 1, 16)]
    checked = 0
    for fee, net, u, e, cat, go in itertools.product(fees, nets, usages, excls, cats, goes):
        t = lucia_terms(
            content_fee=fee, net_days=net, usage=u, exclusivity=e, category=cat, go_live=go
        )
        ev = evaluate(t, LUCIA, [HIDRA], TODAY)
        bare = authorize(t, LUCIA, [HIDRA], [], TODAY)
        if bare.ok:
            assert ev.violations == []
        # Approve everything approvable for this exact hash: still not ok if any BLOCK exists.
        covers = [v.code.value for v in ev.violations if v.kind == Kind.NEEDS_APPROVAL]
        full = authorize(t, LUCIA, [HIDRA], [approve(t, covers)], TODAY)
        has_block = any(v.kind == Kind.BLOCK for v in ev.violations)
        assert full.ok == (not has_block and not ev.need_info and not full.incomplete)
        # An approval for these terms must not change the outcome for different terms.
        nudged = t.model_copy(update={"net_days": (net or 0) + 1})
        alone = authorize(nudged, LUCIA, [HIDRA], [], TODAY).ok
        with_foreign = authorize(nudged, LUCIA, [HIDRA], [approve(t, covers)], TODAY).ok
        assert alone == with_foreign
        checked += 1
    assert checked == len(fees) * len(nets) * len(usages) * len(excls) * len(cats) * len(goes)


def test_tomas_dedicated_video_with_lead_time_issue_needs_two_approvals_in_one():
    t = tomas_terms(
        lines=[Line(key="yt_dedicated")], content_fee=D("9000"), go_live=date(2026, 12, 3)
    )
    auth = authorize(t, TOMAS, [], [], TODAY)
    assert {v.code.value for v in auth.uncovered} == {"approval_deliverable", "lead_time"}


def test_a_priced_offer_needs_no_date_but_closing_and_lead_time_rules_do():
    undated = lucia_terms(go_live=None)
    assert authorize(undated, LUCIA, [], [], TODAY).ok  # Lucía has no lead-time rule
    closing = authorize(undated, LUCIA, [], [], TODAY, closing=True)
    assert not closing.ok and closing.incomplete == ["go_live"]
    # Tomás has a 7-day minimum lead time: the date decides, so it is needed even to offer
    t = authorize(tomas_terms(go_live=None), TOMAS, [], [], TODAY)
    assert not t.ok and "go_live" in t.incomplete
