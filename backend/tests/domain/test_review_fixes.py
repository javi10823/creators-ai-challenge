"""Regression tests for the adversarial review of block 2 (each one reproduced a real hole)."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.domain.authorize import authorize
from app.domain.categories import canon, lineage
from app.domain.policy import Code, Commitment, Kind, commitments_from_terms, evaluate
from app.domain.profile import LUCIA, TOMAS
from app.domain.terms import Line, Presence, Surcharge, Terms
from tests.conftest import TODAY
from tests.helpers import D, exclusivity, lucia_terms, tomas_terms, usage

HIDRA = Commitment(
    "Hidra", "sports drinks", date(2026, 11, 1), date(2027, 1, 15), True, "active_deal"
)


def codes(terms, profile=LUCIA, commitments=()):
    return {v.code for v in evaluate(terms, profile, list(commitments), TODAY).violations}


# --- B1: category matching must not depend on the model's exact string ------------------
@pytest.mark.parametrize(
    "cat",
    [
        "weight-loss supplement",
        "weight loss supplements",
        "Weight_Loss  Supplements",
        "diet pills",
        "beer",
        " Wine ",
        "alcoholic beverages",
        "casino",
        "sports betting",
        "fast-food",
    ],
)
def test_lucia_blocked_categories_by_alias(cat):
    assert Code.BLOCKED_CATEGORY in codes(lucia_terms(category=cat))


@pytest.mark.parametrize(
    "cat", ["supplements", "vitamins", "protein powder", "dietary supplements"]
)
def test_supplement_aliases_need_lucias_approval(cat):
    assert codes(lucia_terms(category=cat)) == {Code.APPROVAL_CATEGORY}


def test_weight_loss_supplements_are_blocked_not_just_approval():
    c = codes(lucia_terms(category="weight loss supplements"))
    assert Code.BLOCKED_CATEGORY in c


@pytest.mark.parametrize(
    "cat", ["betting", "crypto", "cryptocurrency", "forex", "payday loan", "gambling"]
)
def test_tomas_blocked_categories_by_alias(cat):
    assert Code.BLOCKED_CATEGORY in codes(tomas_terms(category=cat), TOMAS)


@pytest.mark.parametrize(
    "cat", ["sports drink", "isotonic beverages", "Energy Drinks", "SPORTS-DRINKS"]
)
def test_hidra_clash_by_alias(cat):
    t = lucia_terms(category=cat, go_live=date(2027, 1, 1))
    assert Code.COMMITMENT_CLASH in codes(t, commitments=[HIDRA])


def test_unknown_category_fails_closed():
    t = lucia_terms(category="quantum widgets")
    assert codes(t) == {Code.CATEGORY_UNVERIFIED}
    assert not authorize(t, LUCIA, [], [], TODAY).ok


def test_blank_category_is_missing_not_allowed():
    for blank in ("", "   ", None):
        t = lucia_terms(category=blank)
        assert t.category is None
        auth = authorize(t, LUCIA, [], [], TODAY)
        assert not auth.ok and "category" in auth.incomplete


def test_lineage_and_canon():
    assert canon("Weight-Loss Supplement") == "weight loss supplements"
    assert "dietary supplement" in lineage("weight loss supplements")


# --- H1: exclusivity locks ITS category, in both directions -----------------------------
def test_exclusivity_in_a_locked_category_clashes_even_if_the_brand_category_is_clean():
    t = lucia_terms(
        category="apparel",
        go_live=date(2026, 12, 20),
        exclusivity=exclusivity(30, fee="300", category="sports drinks"),
    )
    assert Code.COMMITMENT_CLASH in codes(t, commitments=[HIDRA])


def test_closed_agreement_locks_its_exclusivity_category_for_later_brands():
    closed = lucia_terms(
        category="apparel",
        go_live=date(2027, 3, 1),
        exclusivity=exclusivity(30, fee="300", category="sports drinks"),
    )
    locks = commitments_from_terms("One", closed)
    assert any(c.category == "sports drinks" and c.exclusive for c in locks)
    later = lucia_terms(category="sports drinks", go_live=date(2027, 3, 10))
    assert Code.COMMITMENT_CLASH in codes(later, commitments=locks)


def test_unknown_exclusivity_category_is_unverified():
    t = lucia_terms(exclusivity=exclusivity(30, fee="300", category="quantum widgets"))
    assert Code.CATEGORY_UNVERIFIED in codes(t)


# --- M5: paid usage keeps the ads running ----------------------------------------------------
def test_paid_usage_window_counts_against_an_exclusive_commitment():
    locked = Commitment("Rival", "skincare", date(2027, 3, 1), date(2027, 3, 31), True, "agreement")
    ads = lucia_terms(go_live=date(2027, 2, 20), usage=usage(60, fee="9999"))
    assert Code.COMMITMENT_CLASH in codes(ads, commitments=[locked])
    organic = lucia_terms(go_live=date(2027, 2, 20))
    assert codes(organic, commitments=[locked]) == set()


# --- M1: an unpriced line must not switch off the floor for the priced ones ----------------
def test_floor_is_enforced_on_priced_lines_even_with_an_unpriced_one():
    t = lucia_terms(
        lines=[Line(key="ig_reel", quantity=3), Line(key="single_story")], content_fee=D("1")
    )
    c = codes(t)
    assert {Code.CONTENT_BELOW_FLOOR, Code.UNPRICED_DELIVERABLE} <= c


# --- M2: "gifting" with a fee is not gifting ------------------------------------------------
def test_gifting_flag_with_a_paid_fee_still_gets_the_floor_check():
    t = lucia_terms(is_gifting=True, content_fee=D("1"))
    c = codes(t)
    assert Code.CONTENT_BELOW_FLOOR in c and Code.GIFTING not in c


def test_real_gifting_needs_approval():
    assert codes(lucia_terms(is_gifting=True, content_fee=D("0"))) == {Code.GIFTING}


# --- M3: dates -------------------------------------------------------------------------------
def test_go_live_in_the_past_cannot_be_committed():
    t = lucia_terms(go_live=date(2026, 6, 1))
    auth = authorize(t, LUCIA, [], [], TODAY)
    assert not auth.ok and "go_live_in_past" in auth.need_info


def test_go_live_today_is_fine_for_lucia():
    assert authorize(lucia_terms(go_live=TODAY), LUCIA, [], [], TODAY).ok


# --- L1/L2: strict money, immutable terms --------------------------------------------------
@pytest.mark.parametrize(
    "bad", [0.1, 1e30, "1e400", "abc", "-1", "NaN", "Infinity", "10000000000", True]
)
def test_money_rejects_floats_garbage_negatives_and_huge(bad):
    with pytest.raises(ValidationError):
        Terms(content_fee=bad)


def test_money_accepts_text_int_and_decimal_and_normalises_zero():
    assert Terms(content_fee="1200").content_fee == D("1200.00")
    assert Terms(content_fee=1200).content_fee == D("1200.00")
    assert str(Terms(content_fee="-0").content_fee) == "0.00"


def test_terms_are_immutable():
    t = lucia_terms()
    with pytest.raises(ValidationError):
        t.content_fee = D("1")
    with pytest.raises(ValidationError):
        t.usage.fee = D("1")


def test_surcharge_none_clears_numbers_from_json_too():
    s = Surcharge.model_validate({"status": "none", "days": 30, "fee": "5.00"})
    assert s.days is None and s.fee is None and s.status == Presence.NONE


def test_all_new_violations_have_a_kind():
    ev = evaluate(lucia_terms(category="quantum widgets"), LUCIA, [], TODAY)
    assert {v.kind for v in ev.violations} == {Kind.NEEDS_APPROVAL}


def test_terms_cannot_be_changed_after_they_are_built_collections_included():
    """Audit finding: Terms was frozen but its lists were not, so lines could change after the
    hash an approval is bound to was computed."""
    from app.domain.terms import terms_hash

    t = lucia_terms(non_standard=["raw files"])
    h = terms_hash(t)
    with pytest.raises(AttributeError):
        t.lines.append(Line(key="tiktok_video"))  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        t.lines = ()  # type: ignore[misc]
    assert isinstance(t.non_standard, tuple) and terms_hash(t) == h
    # stored JSON still carries arrays, so hashes of terms saved before this change still match
    assert t.model_dump(mode="json")["lines"] == [{"key": "ig_reel", "quantity": 1}]
