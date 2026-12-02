from datetime import date

import pytest

from app.domain.policy import Code, Commitment, Kind, evaluate
from app.domain.profile import LUCIA, TOMAS
from app.domain.terms import Line, Presence, Surcharge
from tests.conftest import TODAY
from tests.helpers import D, exclusivity, lucia_terms, tomas_terms, usage

HIDRA = Commitment(
    "Hidra", "sports drinks", date(2026, 11, 1), date(2027, 1, 15), True, "active_deal"
)
NOVAGEAR = Commitment(
    "NovaGear", "gaming peripherals", date(2026, 10, 1), date(2026, 12, 31), True, "active_deal"
)


def codes(ev):
    return {v.code for v in ev.violations}


def test_compliant_offer_has_no_violations():
    assert evaluate(lucia_terms(), LUCIA, [], TODAY).violations == []


# --- floors ---------------------------------------------------------------------------
def test_fee_equal_to_floor_is_fine_one_cent_below_is_not():
    assert Code.CONTENT_BELOW_FLOOR not in codes(
        evaluate(lucia_terms(content_fee=D("950")), LUCIA, [], TODAY)
    )
    ev = evaluate(lucia_terms(content_fee=D("949.99")), LUCIA, [], TODAY)
    assert Code.CONTENT_BELOW_FLOOR in codes(ev)
    assert all(v.kind == Kind.NEEDS_APPROVAL for v in ev.violations)


def test_floor_is_summed_over_lines():
    t = lucia_terms(lines=[Line(key="ig_reel"), Line(key="ig_stories_3")], content_fee=D("1299"))
    assert Code.CONTENT_BELOW_FLOOR in codes(evaluate(t, LUCIA, [], TODAY))
    t = t.model_copy(update={"content_fee": D("1300")})
    assert Code.CONTENT_BELOW_FLOOR not in codes(evaluate(t, LUCIA, [], TODAY))


def test_fee_above_list_is_fine():
    assert evaluate(lucia_terms(content_fee=D("5000")), LUCIA, [], TODAY).violations == []


# --- usage / exclusivity ------------------------------------------------------------
@pytest.mark.parametrize(("days", "violates"), [(90, False), (91, True), (180, True)])
def test_lucia_usage_max_is_90(days, violates):
    t = lucia_terms(usage=usage(days, fee=str(D("1200") * D("0.3") * ((days + 29) // 30))))
    assert (Code.USAGE_OVER_MAX in codes(evaluate(t, LUCIA, [], TODAY))) is violates


@pytest.mark.parametrize(("days", "violates"), [(60, False), (61, True)])
def test_lucia_exclusivity_max_is_60(days, violates):
    t = lucia_terms(exclusivity=exclusivity(days, fee="9999"))
    assert (Code.EXCLUSIVITY_OVER_MAX in codes(evaluate(t, LUCIA, [], TODAY))) is violates


def test_tomas_limits_differ_from_lucia():
    t = tomas_terms(
        usage=usage(180, fee="9999"), exclusivity=exclusivity(90, fee="9999", category="software")
    )
    assert evaluate(t, TOMAS, [], TODAY).violations == []
    t = tomas_terms(usage=usage(181, fee="9999"))
    assert Code.USAGE_OVER_MAX in codes(evaluate(t, TOMAS, [], TODAY))


def test_waiving_the_usage_fee_is_a_violation():
    t = lucia_terms(usage=usage(30, fee="0"))
    assert Code.USAGE_FEE_BELOW_RATE in codes(evaluate(t, LUCIA, [], TODAY))
    t = lucia_terms(usage=usage(30, fee="360"))  # exactly 30% of 1200
    assert Code.USAGE_FEE_BELOW_RATE not in codes(evaluate(t, LUCIA, [], TODAY))


def test_usage_fee_is_checked_against_the_negotiated_content_fee():
    t = lucia_terms(content_fee=D("1500"), usage=usage(30, fee="360"))  # needs 450
    assert Code.USAGE_FEE_BELOW_RATE in codes(evaluate(t, LUCIA, [], TODAY))


def test_exclusivity_fee_below_rate():
    t = lucia_terms(exclusivity=exclusivity(30, fee="100"))
    assert Code.EXCLUSIVITY_FEE_BELOW_RATE in codes(evaluate(t, LUCIA, [], TODAY))


# --- payment terms -------------------------------------------------------------------
@pytest.mark.parametrize(("net", "violates"), [(30, False), (31, True), (60, True)])
def test_lucia_net_30(net, violates):
    assert (
        Code.NET_TOO_LONG in codes(evaluate(lucia_terms(net_days=net), LUCIA, [], TODAY))
    ) is violates


def test_tomas_net_45_ok_46_not():
    assert Code.NET_TOO_LONG not in codes(evaluate(tomas_terms(net_days=45), TOMAS, [], TODAY))
    assert Code.NET_TOO_LONG in codes(evaluate(tomas_terms(net_days=46), TOMAS, [], TODAY))


# --- categories -------------------------------------------------------------------------
@pytest.mark.parametrize("cat", ["alcohol", "Betting", "  FAST  food ", "weight-loss supplements"])
def test_lucia_blocked_categories_block_regardless_of_case_and_spacing(cat):
    ev = evaluate(lucia_terms(category=cat), LUCIA, [], TODAY)
    assert Code.BLOCKED_CATEGORY in codes(ev)
    assert any(v.kind == Kind.BLOCK for v in ev.violations)


def test_dietary_supplement_needs_approval_but_is_not_blocked():
    ev = evaluate(lucia_terms(category="dietary supplement"), LUCIA, [], TODAY)
    assert codes(ev) == {Code.APPROVAL_CATEGORY}


def test_tomas_blocked_categories():
    for cat in ("crypto / trading", "betting and casinos", "payday loans"):
        assert Code.BLOCKED_CATEGORY in codes(evaluate(tomas_terms(category=cat), TOMAS, [], TODAY))


# --- active deals --------------------------------------------------------------------------
def test_hidra_blocks_sports_drinks_until_mid_january_inclusive():
    on_last_day = lucia_terms(category="sports drinks", go_live=date(2027, 1, 15))
    assert Code.COMMITMENT_CLASH in codes(evaluate(on_last_day, LUCIA, [HIDRA], TODAY))
    day_after = lucia_terms(category="sports drinks", go_live=date(2027, 1, 16))
    assert evaluate(day_after, LUCIA, [HIDRA], TODAY).violations == []


def test_exclusivity_window_that_reaches_into_the_deal_clashes():
    t = lucia_terms(
        category="sports drinks",
        go_live=date(2027, 1, 20),
        exclusivity=exclusivity(30, fee="300", category="sports drinks"),
    )
    assert evaluate(t, LUCIA, [HIDRA], TODAY).violations == []  # starts after Hidra ends
    early = lucia_terms(category="sports drinks", go_live=date(2026, 12, 10))
    assert Code.COMMITMENT_CLASH in codes(evaluate(early, LUCIA, [HIDRA], TODAY))


def test_clash_cannot_be_decided_without_a_go_live_date():
    t = lucia_terms(category="sports drinks", go_live=None)
    ev = evaluate(t, LUCIA, [HIDRA], TODAY)
    assert ev.need_info == ["go_live"]


def test_other_categories_ignore_the_deal():
    assert evaluate(lucia_terms(category="skincare"), LUCIA, [HIDRA], TODAY).violations == []


def test_novagear_exclusive_through_december_31():
    dec = tomas_terms(category="gaming peripherals", go_live=date(2026, 12, 31))
    assert Code.COMMITMENT_CLASH in codes(evaluate(dec, TOMAS, [NOVAGEAR], TODAY))
    jan = tomas_terms(category="gaming peripherals", go_live=date(2027, 1, 1))
    assert evaluate(jan, TOMAS, [NOVAGEAR], TODAY).violations == []


def test_agreement_closed_in_the_app_also_clashes_when_exclusive():
    closed = Commitment("AcmeCo", "skincare", date(2027, 2, 1), date(2027, 3, 3), True, "agreement")
    t = lucia_terms(category="skincare", go_live=date(2027, 2, 20))
    assert Code.COMMITMENT_CLASH in codes(evaluate(t, LUCIA, [closed], TODAY))


def test_new_exclusivity_clashes_with_a_non_exclusive_commitment_inside_its_window():
    other = Commitment(
        "AcmeCo", "skincare", date(2027, 2, 10), date(2027, 2, 10), False, "agreement"
    )
    t = lucia_terms(go_live=date(2027, 2, 1), exclusivity=exclusivity(30, fee="300"))
    assert Code.COMMITMENT_CLASH in codes(evaluate(t, LUCIA, [other], TODAY))
    plain = lucia_terms(go_live=date(2027, 2, 1))
    assert evaluate(plain, LUCIA, [other], TODAY).violations == []


# --- lead time, language, gifting, deliverables ------------------------------------------
def test_tomas_needs_a_week_of_lead_time():
    seven = tomas_terms(go_live=date(2026, 12, 8))
    six = tomas_terms(go_live=date(2026, 12, 7))
    assert Code.LEAD_TIME not in codes(evaluate(seven, TOMAS, [], TODAY))
    assert Code.LEAD_TIME in codes(evaluate(six, TOMAS, [], TODAY))


def test_lucia_has_no_lead_time_rule():
    assert Code.LEAD_TIME not in codes(
        evaluate(lucia_terms(go_live=date(2026, 12, 2)), LUCIA, [], TODAY)
    )


def test_tomas_english_content_needs_approval_lucia_english_is_fine():
    assert Code.CONTENT_LANGUAGE in codes(
        evaluate(tomas_terms(content_language="en"), TOMAS, [], TODAY)
    )
    assert evaluate(lucia_terms(content_language="en"), LUCIA, [], TODAY).violations == []


@pytest.mark.parametrize("written", ["English", "english", "inglés", " EN "])
def test_a_language_name_is_the_same_as_its_code(written):
    """Live UI case: the model wrote "English" and a Reel for Lucía (who works in English) was
    refused as outside her languages, so a simple deal was escalated."""
    assert lucia_terms(content_language=written) == lucia_terms(content_language="en")
    assert evaluate(lucia_terms(content_language=written), LUCIA, [], TODAY).violations == []
    assert Code.CONTENT_LANGUAGE in codes(
        evaluate(tomas_terms(content_language=written), TOMAS, [], TODAY)
    )


def test_an_unknown_language_still_needs_approval():
    assert Code.CONTENT_LANGUAGE in codes(
        evaluate(lucia_terms(content_language="French"), LUCIA, [], TODAY)
    )


def test_packaged_food_is_a_known_category_but_fast_food_stays_blocked():
    assert evaluate(lucia_terms(category="packaged food"), LUCIA, [], TODAY).violations == []
    assert Code.BLOCKED_CATEGORY in codes(
        evaluate(lucia_terms(category="fast food"), LUCIA, [], TODAY)
    )


def test_gifting_needs_approval_and_skips_the_floor_check():
    t = lucia_terms(content_fee=D("0"), is_gifting=True)
    assert codes(evaluate(t, LUCIA, [], TODAY)) == {Code.GIFTING}


def test_zero_fee_without_gifting_is_below_floor():
    assert Code.CONTENT_BELOW_FLOOR in codes(
        evaluate(lucia_terms(content_fee=D("0")), LUCIA, [], TODAY)
    )


def test_dedicated_video_needs_tomas_approval():
    t = tomas_terms(lines=[Line(key="yt_dedicated")], content_fee=D("9000"))
    assert codes(evaluate(t, TOMAS, [], TODAY)) == {Code.APPROVAL_DELIVERABLE}


def test_deliverable_not_on_the_rate_card_needs_the_creator_to_price_it():
    t = lucia_terms(lines=[Line(key="ig_reel"), Line(key="ig_story_single")], content_fee=D("1500"))
    ev = evaluate(t, LUCIA, [], TODAY)
    assert Code.UNPRICED_DELIVERABLE in codes(ev)
    assert Code.CONTENT_BELOW_FLOOR not in codes(ev)  # floor cannot be computed


def test_non_standard_requests_always_need_approval():
    t = lucia_terms(non_standard=["perpetual usage", "raw footage"])
    ev = evaluate(t, LUCIA, [], TODAY)
    assert [v.code for v in ev.violations] == [Code.NON_STANDARD, Code.NON_STANDARD]


def test_unknown_fields_do_not_raise_violations():
    from app.domain.terms import Terms

    ev = evaluate(Terms(), LUCIA, [], TODAY)
    assert ev.violations == [] and ev.need_info == []


def test_surcharge_status_none_clears_numbers():
    s = Surcharge(status=Presence.NONE, days=30, fee=D("5"))
    assert s.days is None and s.fee is None


def test_a_broad_label_overlapping_an_exclusive_deal_is_the_creators_call_not_a_decline():
    """A brand filed under "hardware" may or may not sell gaming peripherals: ask Tomás."""
    broad = tomas_terms(category="hardware", go_live=date(2026, 12, 20))
    ev = evaluate(broad, TOMAS, [NOVAGEAR], TODAY)
    assert Code.POSSIBLE_CLASH in codes(ev) and Code.COMMITMENT_CLASH not in codes(ev)
    assert all(v.kind != Kind.BLOCK for v in ev.violations if v.code == Code.POSSIBLE_CLASH)
