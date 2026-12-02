"""Pure helpers the nodes share: grounding the brand's numbers and staging the chosen action."""

from decimal import Decimal

import pytest

from app.agent.nodes.common import ground, language_of, numbers_in, per_piece_to_total
from app.agent.nodes.negotiate import _stage_for
from app.domain.terms import Line
from tests.helpers import lucia_terms


def test_numbers_in_reads_thousands_k_and_decimals():
    assert numbers_in("We can do $1,200 or 1.5k, maybe 900.50") == {
        Decimal("1200"),
        Decimal("1500"),
        Decimal("900.50"),
    }


def test_ground_keeps_a_fee_the_brand_wrote():
    terms = lucia_terms(content_fee=Decimal("900"))
    assert ground(terms, ["Our budget is $900 for one Reel"]).content_fee == Decimal("900.00")


def test_ground_drops_a_fee_the_brand_never_wrote():
    """The model must not invent a budget: an amount nobody said is removed, not trusted."""
    terms = lucia_terms(content_fee=Decimal("2500"))
    assert ground(terms, ["Hi! What would one Reel cost?"]).content_fee is None


def test_ground_compares_numbers_not_text():
    """'1.2k' and '1,200' are the same amount; '12000' is not."""
    assert ground(lucia_terms(content_fee=Decimal("1200")), ["about 1.2k"]).content_fee is not None
    assert ground(lucia_terms(content_fee=Decimal("1200")), ["12000 views"]).content_fee is None


@pytest.mark.parametrize(
    "text", ["€1.2k", "1.200 €", "EUR 1,200", "1200 euros", "£1,200", "1.2k EUR"]
)
def test_ground_ignores_amounts_written_in_another_currency(text):
    """Rate cards are in USD: '€1,200' is not grounds for a $1,200 fee."""
    terms = lucia_terms(content_fee=Decimal("1200"))
    assert ground(terms, [f"Our budget is {text} total"]).content_fee is None


def test_ground_keeps_the_dollar_amount_next_to_a_foreign_one():
    terms = lucia_terms(content_fee=Decimal("1300"))
    assert ground(terms, ["€1.2k, or if you prefer $1,300"]).content_fee == Decimal("1300.00")


def test_language_falls_back_to_english():
    assert language_of("es") == "es"
    assert language_of("fr") == "en"
    assert language_of(None) == "en"


def test_stage_for_maps_each_action_and_escalate_goes_to_the_creator():
    assert _stage_for({"type": "propose", "terms": {"x": 1}, "rationale": "r"})["kind"] == "offer"
    decline = _stage_for({"type": "decline", "reason": "blocked_category", "reopen_after": None})
    assert decline == {
        "kind": "decline",
        "facts": {"reason": "blocked_category", "reopen_after": None},
    }
    ask = _stage_for({"type": "ask", "missing": ["go_live"], "note": "n"})
    assert ask == {"kind": "ask", "facts": {"missing": ["go_live"], "note": "n"}}
    assert _stage_for({"type": "escalate"}) is None


def test_per_piece_price_times_pieces():
    three = lucia_terms(content_fee=Decimal("1200"), lines=(Line(key="ig_reel", quantity=3),))
    assert per_piece_to_total(three).content_fee == Decimal("3600.00")
    one = lucia_terms(content_fee=Decimal("1200"))
    assert per_piece_to_total(one).content_fee == Decimal("1200.00")
    mixed = lucia_terms(
        content_fee=Decimal("500"), lines=(Line(key="ig_reel"), Line(key="tiktok_video"))
    )
    assert per_piece_to_total(mixed).content_fee == Decimal("1000.00")
