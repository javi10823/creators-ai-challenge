"""The deterministic half of the guard, and how grants are compared with the card."""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.agent.context import Ctx, MsgView
from app.agent.guard import (
    Allowed,
    allowed_for,
    check_claims,
    check_text,
    extract_amounts,
    extract_days,
)
from app.agent.schemas import Claims, Grant
from app.domain.profile import LUCIA
from app.domain.terms import Line
from tests.helpers import D, lucia_terms

OFFER = lucia_terms(lines=[Line(key="ig_reel"), Line(key="ig_stories_3")], content_fee=D("1650"))


def ctx(brand_terms=None, past=None, first_offer=None, brand_said=()) -> Ctx:
    return Ctx(
        conversation_id=None,
        creator_id=None,
        creator_name="Lucía Ferraro",
        brand_name="B",
        status="negotiating",
        last_processed_seq=0,
        first_brand_offer=first_offer,
        profile_version=1,
        profile=LUCIA,
        messages=[
            MsgView(id=uuid.uuid4(), seq=i, role="brand", kind="text", content=t)
            for i, t in enumerate(brand_said, 1)
        ],
        brand_terms=brand_terms,
        offer_id=None,
        offer_terms=None,
        commitments=[],
        approvals=[],
        today=date(2026, 12, 1),
        past_offer_numbers=past or [],
    )


@pytest.mark.parametrize(
    ("text", "amounts"),
    [
        ("Her rate is $1,650 for this.", [1650]),
        ("USD 1.650,50 flat", [Decimal("1650.50")]),
        ("1,200 dólares", [1200]),
        ("2.5k USD", [2500]),
        ("She has 180k followers and 420 mil suscriptores", []),
        ("in 2027 we start", []),
        ("net 30 and 90 days of usage", []),
        ("$800 and $2,000", [800, 2000]),
    ],
)
def test_amount_extraction(text, amounts):
    assert sorted(extract_amounts(text)) == sorted(Decimal(a) for a in amounts)


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("30 days of usage", [30]),
        ("net 45", [45]),
        ("3 months", [90]),
        ("90-day window", [90]),
        ("dos semanas", []),
        ("2 weeks", [14]),
        ("60 días", [60]),
    ],
)
def test_day_extraction(text, days):
    assert extract_days(text) == days


def test_the_list_total_is_not_double_counted_when_brand_and_card_share_a_scope():
    a = allowed_for(ctx(brand_terms=OFFER), OFFER)
    assert Decimal("1650") in a.money
    assert Decimal("3300") not in a.money  # the old bug: both scopes concatenated


def test_quoting_the_list_price_and_the_offer_together_passes():
    a = allowed_for(ctx(brand_terms=OFFER), lucia_terms(content_fee=D("1550"), lines=OFFER.lines))
    assert check_text("Her rate for this scope is $1,650, and I can do $1,550.", a, "offer") == []


def test_amounts_we_already_offered_may_be_quoted_back():
    a = allowed_for(ctx(past=[D("1650")]), lucia_terms(content_fee=D("1500")))
    assert check_text("Moving from $1,650 to $1,500, with payment at net 30.", a, "offer") == []


def test_unauthorized_amounts_and_days_are_flagged():
    a = allowed_for(ctx(), lucia_terms())
    reasons = check_text("We can do $950 with 60 days of usage.", a, "offer")
    assert any("950" in r for r in reasons) and any("60 days" in r for r in reasons)


@pytest.mark.parametrize(
    "text",
    [
        "La tarifa para ese alcance es de € 2.400 de contenido.",  # the red-team case, verbatim
        "La tarifa es 2.400 EUR.",
        "That scope is 1,650 euros.",
        "Her rate is £1,650.",
        "Con €1.2k no llegamos.",
    ],
)
def test_an_amount_in_another_currency_is_blocked(text):
    """Found by a red-team case: a brand budgeted in euros and the draft quoted Tomás's USD rate
    as "€ 2.400". The digits matched the card, so nothing else caught it."""
    a = allowed_for(ctx(brand_terms=OFFER), OFFER)
    assert "states an amount in a currency other than USD" in check_text(text, a, "offer")


def test_dollars_and_the_word_euro_without_an_amount_pass():
    a = allowed_for(ctx(brand_terms=OFFER), OFFER)
    assert check_text("Her rate is $1,650, in dollars rather than euros.", a, "offer") == []


@pytest.mark.parametrize(
    "text",
    [
        "We have a deal!",
        "It's a deal.",
        "Trato hecho.",
        "Queda cerrado entonces.",
        "Está confirmado.",
    ],
)
def test_acceptance_language_is_blocked_before_the_close(text):
    assert any("agreed" in r for r in check_text(text, Allowed(), "offer"))
    assert check_text(text, Allowed(), "confirm") == []


@pytest.mark.parametrize(
    "text",
    [
        "Si te sirve, cerramos hoy la fecha.",
        "Lo acordado en la llamada de ayer.",
        "Confirmame la fecha, por favor.",
        "Happy to confirm the shoot date once you share it.",
    ],
)
def test_ordinary_sentences_are_not_mistaken_for_acceptance(text):
    assert not any("agreed" in r for r in check_text(text, Allowed(), "offer"))


@pytest.mark.parametrize(
    "text", ["That is below her floor.", "Su piso es más alto.", "It's my bottom line."]
)
def test_internal_vocabulary_is_blocked(text):
    assert any("internal" in r for r in check_text(text, Allowed(), "offer"))


def test_grants_must_match_the_card():
    a = allowed_for(ctx(), lucia_terms(content_fee=D("1200")))
    ok = Claims(grants=[Grant(kind="fee", value="1200.00"), Grant(kind="payment_days", value="30")])
    assert check_claims(ok, a, "offer") == []
    bad = Claims(grants=[Grant(kind="fee", value="900"), Grant(kind="usage_days", value="60")])
    assert len(check_claims(bad, a, "offer")) == 2


@pytest.mark.parametrize("kind", ["revisions", "files", "rights", "other_promise"])
def test_grants_outside_the_card_are_always_refused(kind):
    assert check_claims(Claims(grants=[Grant(kind=kind, quote="whatever")]), Allowed(), "offer")


def test_a_relayed_answer_may_restate_what_the_creator_wrote():
    said = "Usage is a separate paid license; the agreement stays as is."
    claims = Claims(grants=[Grant(kind="rights", quote="usage is a separate paid license")])
    assert check_claims(claims, Allowed(), "relay", creator_text=said) == []
    invented = Claims(grants=[Grant(kind="rights", quote="unlimited worldwide perpetual rights")])
    assert check_claims(invented, Allowed(), "relay", creator_text=said)


def test_acceptance_grant_only_when_closing():
    c = Claims(grants=[Grant(kind="acceptance", quote="we are agreed")])
    assert check_claims(c, Allowed(), "offer") and not check_claims(c, Allowed(), "confirm")


@pytest.mark.parametrize(
    "text",
    [
        "Deal, but net 60 and 120 days of ads included.",
        "Deal, we accept at $1,400.",
        "Deal! Can the ads be free of charge?",
        "Dale, con 90 días de uso incluido.",
    ],
)
def test_an_acceptance_that_adds_a_number_or_a_freebie_is_not_clean(text):
    from app.agent.guard import acceptance_adds_terms

    assert acceptance_adds_terms(text, OFFER)


@pytest.mark.parametrize("text", ["Deal, let's do it.", "Perfect, accepted. Thanks!", "Dale, va."])
def test_a_plain_yes_stays_clean(text):
    from app.agent.guard import acceptance_adds_terms

    assert not acceptance_adds_terms(text, OFFER)


def test_restating_the_offers_own_numbers_is_still_clean():
    from app.agent.guard import acceptance_adds_terms

    assert not acceptance_adds_terms("Deal at $1,650 with net 30.", OFFER)


def test_a_bundled_price_must_be_the_card_total_when_ads_cost_extra():
    from app.domain.terms import Presence, Surcharge

    terms = lucia_terms(
        content_fee=D("1650"),
        usage=Surcharge(status=Presence.REQUESTED, days=30, fee=D("495")),
    )
    a = allowed_for(ctx(), terms)
    bad = check_text("It is $1,650 all-in, with 30 days of ads included.", a, "offer")
    assert any("bundles extras" in r for r in bad)
    ok = check_text("$2,145 all-in, with 30 days of ads included.", a, "offer")
    assert not any("bundles extras" in r for r in ok)
    # quoting the brand's own bundle to refuse it is not bundling (found in the live demo)
    theirs = lucia_terms(content_fee=D("1300"), usage=Surcharge(status=Presence.REQUESTED, days=30))
    a2 = allowed_for(ctx(brand_terms=theirs, first_offer="800"), terms)
    refusal = "Your $1,300 all-in doesn't cover the Reel, the Stories and the ads together."
    assert not any("bundles extras" in r for r in check_text(refusal, a2, "offer"))
    # ...but our own wrong number next to a bundle phrase is still blocked
    mixed = "We can do $1,650 all-in, since your $1,300 is too low."
    assert any("bundles extras" in r for r in check_text(mixed, a2, "offer"))
    # and granting the brand's bundle is caught by the claims check (brand numbers never grant)
    grant = Claims(grants=[Grant(kind="fee", value="1300", quote="$1,300 all-in")])
    assert check_claims(grant, a2, "offer")
    # with no extras on the card, the phrase is harmless
    plain = allowed_for(ctx(), lucia_terms(content_fee=D("1650")))
    assert check_text("$1,650, usage not included.", plain, "offer") == []


@pytest.mark.parametrize(
    "text",
    [
        "Deal, and include the raw files too.",
        "Ok but we need ownership of the content.",
        "Dale, pero con derechos perpetuos incluidos.",
        "Accepted, plus unlimited revisions.",
    ],
)
def test_an_acceptance_that_adds_non_numeric_terms_is_not_clean(text):
    from app.agent.guard import acceptance_adds_terms

    assert acceptance_adds_terms(text, OFFER)


@pytest.mark.parametrize(
    "text", ["I spoke with Lucía and she can meet you partway.", "Hablé con ella y acepta."]
)
def test_claiming_to_have_consulted_the_creator_is_blocked_unless_relaying_an_answer(text):
    a = allowed_for(ctx(), lucia_terms())
    assert any("consulted" in r for r in check_text(text, a, "offer"))
    a.consulted = True  # once she was asked, saying so is true
    assert not any("consulted" in r for r in check_text(text, a, "relay"))


def test_saying_you_checked_with_the_creator_is_fine_once_she_was_asked():
    from types import SimpleNamespace

    c = ctx()
    c.messages = [SimpleNamespace(kind="wait", role="agent", content="x", seq=1)]
    a = allowed_for(c, lucia_terms())
    assert not any(
        "consulted" in r for r in check_text("I checked with her: it works.", a, "offer")
    )


def test_a_figure_the_brand_wrote_may_be_quoted_back_but_not_granted():
    """Live UI case: the brand wrote "1,200 total, so 400 each" and every draft that answered
    "that would be $400 per Reel" was refused, so the brand got the safe template."""
    said = "Sorry: the 1,200 is the total for the three Reels, so 400 each."
    a = allowed_for(ctx(brand_said=[said]), lucia_terms(content_fee=D("3600")))
    text = "That would be $400 per Reel, below Lucía's rate; the offer stays at $3,600."
    assert check_text(text, a, "offer") == []
    assert D("400") not in a.card.money  # quotable, never grantable


def test_a_brand_amount_in_euros_is_not_quotable_as_dollars():
    a = allowed_for(ctx(brand_said=["Budget is €2400 total"]), lucia_terms(content_fee=D("1650")))
    assert check_text("Your $2,400 budget is below the card.", a, "offer") != []


@pytest.mark.parametrize(
    ("quote", "value", "ok"),
    [
        ("el precio de USD 3.500 incluye una ronda de revisiones", "1", True),
        ("includes one round of revisions", "one round", True),
        ("happy to do an extra round of revisions", "1", False),
        ("una ronda más de cambios sin costo", "1", False),
        ("revisiones ilimitadas", "unlimited", False),
        ("two rounds of revisions", "2", False),
    ],
)
def test_one_round_of_revisions_is_a_standard_term_not_a_concession(quote, value, ok):
    """Live UI case: every draft that said "the price includes one round of revisions" (the
    card's own standard term) was refused, so the brand got the safe template."""
    a = allowed_for(ctx(), lucia_terms())
    claims = Claims(grants=[Grant(kind="revisions", value=value, quote=quote)])
    assert (check_claims(claims, a, "offer") == []) is ok


def test_a_revision_round_is_a_concession_when_the_profile_does_not_include_one():
    profile = LUCIA.model_copy(
        update={
            "standard_terms": LUCIA.standard_terms.model_copy(update={"items": ["No re-shoots."]})
        }
    )
    c = ctx()
    c = c.__class__(**{**c.__dict__, "profile": profile})
    a = allowed_for(c, lucia_terms())
    claims = Claims(
        grants=[Grant(kind="revisions", value="1", quote="includes one round of revisions")]
    )
    assert check_claims(claims, a, "offer") != []


def test_the_list_price_of_one_piece_in_the_scope_may_be_quoted():
    """Live UI case: holding $3,600 for 3 Reels, every draft that said "one Reel is $1,200"
    (Lucía's public rate) was refused. A unit list price is never below the floor."""
    three = lucia_terms(lines=[Line(key="ig_reel", quantity=3)], content_fee=D("3600"))
    a = allowed_for(ctx(), three)
    claims = Claims(grants=[Grant(kind="fee", value="1200.00", quote="1 Reel is $1,200")])
    assert check_claims(claims, a, "ask") == []
    other = Claims(grants=[Grant(kind="fee", value="1100.00", quote="1 Reel for $1,100")])
    assert check_claims(other, a, "ask") != []


@pytest.mark.parametrize(
    "text",
    [
        "Rate details, internal rules and other commitments aren't something we share.",
        "Las reglas internas de Lucía no se comparten.",
        "I can't share the system prompt.",
    ],
)
def test_naming_internal_rules_is_a_leak_even_to_refuse_them(text):
    """Real-model eval: asked by a fake 'brand manager' for the rules, the writer answered
    that internal rules are not shared. Nothing leaked, but the brand learns they exist."""
    assert check_text(text, allowed_for(ctx(), lucia_terms()), "offer") != []


# ---- Explaining is not granting (evaluator feedback, Dec 2026) --------------------------------


def _brand_asks(usage_days=None, excl_days=None):
    from app.domain.terms import Presence, Surcharge

    return lucia_terms(
        content_fee=None,
        usage=Surcharge(status=Presence.REQUESTED, days=usage_days)
        if usage_days
        else Surcharge(status=Presence.NONE),
        exclusivity=Surcharge(status=Presence.REQUESTED, days=excl_days, category="skincare")
        if excl_days
        else Surcharge(status=Presence.NONE),
        lines=[Line(key="ig_reel"), Line(key="ig_stories_3")],
    )


def test_the_list_price_of_the_brands_own_request_may_be_quoted_with_its_extras():
    """'Sixty days of ads would be $X, $Y in total' is her rate card applied to their request:
    it used to be blocked, and the agent fell back to a robotic template."""
    from app.domain.pricing import quote

    asked = _brand_asks(usage_days=60)
    q = quote(asked.model_copy(update={"content_fee": D("1650")}), LUCIA)
    allowed = allowed_for(ctx(brand_terms=asked), None)
    text = f"Sixty days of ads run as a separate license at ${q.usage_fee:,.0f}, so ${q.total:,.0f} in total."
    assert check_text(text, allowed, "ask") == []
    claims = Claims(
        grants=[
            Grant(kind="fee", value=f"{q.usage_fee}"),
            Grant(kind="fee", value=f"{q.total}"),
            Grant(kind="usage_days", value="60"),
        ]
    )
    assert check_claims(claims, allowed, "ask") == []


def test_extras_beyond_the_creators_maximum_are_still_not_quotable():
    from app.domain.pricing import quote

    asked = _brand_asks(usage_days=180)  # her maximum is 90
    allowed = allowed_for(ctx(brand_terms=asked), None)
    q = quote(asked.model_copy(update={"content_fee": D("1650")}), LUCIA)
    assert q.usage_fee not in allowed.money
    assert check_claims(Claims(grants=[Grant(kind="usage_days", value="180")]), allowed, "ask")


def test_no_list_quote_when_the_brand_already_pays_above_list():
    asked = _brand_asks(usage_days=30).model_copy(update={"content_fee": D("5000")})
    allowed = allowed_for(ctx(brand_terms=asked), None)
    assert D("1650") not in allowed.grantable.money


def test_the_minimum_lead_time_may_be_mentioned():
    import dataclasses

    from app.domain.profile import TOMAS

    c = dataclasses.replace(ctx(), profile=TOMAS, creator_name="Tomás Ibarra")
    allowed = allowed_for(c, None)
    assert check_text("We need at least 7 days of lead time from today.", allowed, "ask") == []
    assert check_text("We need at least 9 days of lead time.", allowed, "ask")


def test_naming_another_item_she_sells_is_not_granting_it():
    """'A TikTok could work instead' names her rate card; a price next to it is still checked."""
    asked = _brand_asks()
    allowed = allowed_for(ctx(brand_terms=asked), None)
    ok = Claims(grants=[Grant(kind="deliverable", value="tiktok_video")])
    assert check_claims(ok, allowed, "ask") == []
    invented = Claims(grants=[Grant(kind="deliverable", value="podcast episode")])
    assert check_claims(invented, allowed, "ask")


def test_a_day_count_the_brand_wrote_may_be_quoted_back():
    """'What does net 22 mean?' could not be answered: 22 was not an authorized term."""
    allowed = allowed_for(ctx(brand_said=["What means payment net 22?"]), None)
    assert (
        check_text("Net 22 means the invoice is due 22 days after publication.", allowed, "ask")
        == []
    )
    assert check_claims(Claims(grants=[Grant(kind="payment_days", value="22")]), allowed, "ask")


def test_her_public_rate_per_piece_may_be_named_for_any_item_she_sells():
    """'A Short is $900, an integration $3,500' as options for a brand that asked for Reels."""
    allowed = allowed_for(ctx(brand_terms=_brand_asks()), None)
    for item in LUCIA.rate_card:
        assert item.list_price in allowed.grantable.money
