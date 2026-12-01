from decimal import Decimal

import pytest

from app.domain.pricing import (
    blocks,
    bundle_fee,
    content_range,
    fill_surcharges,
    quote,
    surcharge_required,
)
from app.domain.profile import LUCIA, TOMAS
from app.domain.terms import Line, Terms
from tests.helpers import D, exclusivity, lucia_terms, tomas_terms, usage


def test_plan_worked_example_lucia_reel_plus_stories_with_30_days_usage():
    t = lucia_terms(
        lines=[Line(key="ig_reel"), Line(key="ig_stories_3")],
        content_fee=D("1650"),
        usage=usage(30),
    )
    q = quote(fill_surcharges(t, LUCIA), LUCIA)
    assert q.content_fee == D("1650.00")
    assert q.usage_fee == D("495.00")  # 30% of 1650
    assert q.total == D("2145.00")
    assert q.minimum_total == D("1690.00")  # floor 1300 + 30% of 1300


@pytest.mark.parametrize(
    ("days", "expected"),
    [(1, 1), (29, 1), (30, 1), (31, 2), (60, 2), (61, 3), (90, 3), (180, 6)],
)
def test_blocks_round_up(days, expected):
    assert blocks(days) == expected


def test_surcharge_45_days_is_two_blocks_not_one_and_a_half():
    assert surcharge_required(D("30"), 45, D("1000")) == D("600.00")


def test_surcharge_rounds_half_up_to_cents():
    # 25% of 1.01 * 1 block = 0.2525 -> 0.25 ; 0.2550 -> 0.26
    assert surcharge_required(D("25"), 30, D("1.01")) == D("0.25")
    assert surcharge_required(D("25"), 30, D("1.02")) == D("0.26")


def test_surcharges_are_added_not_compounded():
    t = lucia_terms(content_fee=D("1000"), usage=usage(30), exclusivity=exclusivity(30))
    q = quote(fill_surcharges(t, LUCIA), LUCIA)
    assert q.usage_fee == D("300.00")
    assert q.exclusivity_fee == D("250.00")
    assert q.total == D("1550.00")


def test_fill_surcharges_never_lowers_an_explicit_fee():
    t = lucia_terms(usage=usage(30, fee="100"))
    assert fill_surcharges(t, LUCIA).usage.fee == D("100.00")


def test_total_is_sum_of_displayed_lines():
    t = lucia_terms(content_fee=D("1234.56"), usage=usage(30), exclusivity=exclusivity(60))
    q = quote(fill_surcharges(t, LUCIA), LUCIA)
    assert q.total == q.content_fee + q.usage_fee + q.exclusivity_fee


def test_list_is_not_a_ceiling_surcharges_follow_the_negotiated_fee():
    t = lucia_terms(content_fee=D("1500"), usage=usage(30))
    q = quote(fill_surcharges(t, LUCIA), LUCIA)
    assert q.usage_fee == D("450.00")  # 30% of 1500, not of the 1200 list


def test_bundle_applies_from_three_units_and_never_goes_below_floor():
    three = [Line(key="ig_reel"), Line(key="ig_stories_3"), Line(key="tiktok_video")]
    assert content_range(LUCIA, three).list_total == D("2650.00")
    assert bundle_fee(LUCIA, three) == D("2385.00")  # 10% off, floor is 2100
    assert bundle_fee(LUCIA, three[:2]) is None  # reel + stories set = 2 units


def test_stories_set_counts_as_one_unit():
    assert bundle_fee(LUCIA, [Line(key="ig_stories_3")]) is None


def test_bundle_floor_clamp():
    # Two TikToks and a story set: list 2450, 10% off = 2205, floor 800*2+350 = 1950 -> 2205
    lines = [Line(key="tiktok_video", quantity=2), Line(key="ig_stories_3")]
    assert bundle_fee(LUCIA, lines) == D("2205.00")


def test_tomas_has_no_bundle():
    assert bundle_fee(TOMAS, [Line(key="yt_short", quantity=5)]) is None


def test_tomas_surcharges():
    t = tomas_terms(content_fee=D("3500"), usage=usage(60), exclusivity=exclusivity(30))
    q = quote(fill_surcharges(t, TOMAS), TOMAS)
    assert q.usage_fee == D("1400.00")  # 20% * 2 blocks
    assert q.exclusivity_fee == D("1050.00")  # 30% * 1 block


def test_unpriced_line_is_reported_and_excluded_from_range():
    rng = content_range(LUCIA, [Line(key="ig_reel"), Line(key="carousel")])
    assert rng.unpriced == ["carousel"]
    assert rng.list_total == D("1200.00")


def test_terms_hash_is_stable_and_order_independent():
    from app.domain.terms import terms_hash

    a = Terms(lines=[Line(key="b"), Line(key="a")], content_fee=D("10"))
    b = Terms(lines=[Line(key="a"), Line(key="b")], content_fee=Decimal("10.00"))
    assert terms_hash(a) == terms_hash(b)
    assert terms_hash(a) != terms_hash(Terms(lines=a.lines, content_fee=D("10.01")))
