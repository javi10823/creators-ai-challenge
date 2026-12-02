from app.domain.compare import brand_is_strictly_better
from app.domain.terms import Line, Presence, Surcharge, Terms
from tests.helpers import D, lucia_terms, usage


def test_brand_offering_more_for_same_scope_is_better_than_a_lower_counter():
    brand = lucia_terms(content_fee=D("1500"))
    assert brand_is_strictly_better(brand, lucia_terms(content_fee=D("1200")))


def test_equal_terms_are_not_strictly_better_so_we_can_formalise_them():
    t = lucia_terms(content_fee=D("1300"))
    assert not brand_is_strictly_better(t, t)


def test_counter_above_the_brand_offer_is_fine():
    assert not brand_is_strictly_better(
        lucia_terms(content_fee=D("1000")), lucia_terms(content_fee=D("1200"))
    )


def test_different_scope_is_not_comparable():
    brand = lucia_terms(content_fee=D("5000"), lines=[Line(key="tiktok_video")])
    assert not brand_is_strictly_better(brand, lucia_terms(content_fee=D("1200")))


def test_brand_offering_less_usage_is_better_at_the_same_money():
    brand = lucia_terms(usage=usage(30, "360"))
    ours = lucia_terms(usage=usage(60, "360"))
    assert brand_is_strictly_better(brand, ours)


def test_better_money_but_more_obligation_is_a_trade_off_not_dominance():
    brand = lucia_terms(content_fee=D("2000"), usage=usage(90, "600"))
    assert not brand_is_strictly_better(brand, lucia_terms(content_fee=D("1200")))


def test_unspecified_brand_payment_terms_do_not_hide_a_better_fee():
    brand = lucia_terms(content_fee=D("1500"), net_days=None)
    assert brand_is_strictly_better(brand, lucia_terms(content_fee=D("1200")))


def test_usage_the_brand_never_mentioned_is_not_a_request_so_its_higher_fee_still_counts():
    brand = Terms(
        lines=[Line(key="ig_reel")], content_fee=D("1500"), usage=Surcharge(status=Presence.UNKNOWN)
    )
    assert brand_is_strictly_better(brand, lucia_terms(content_fee=D("1200")))
