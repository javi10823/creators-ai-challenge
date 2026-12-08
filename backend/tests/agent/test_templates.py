"""Safe templates: what goes out when no draft passes the guard. They must still read like a
person mid-conversation (evaluator feedback, Dec 2026)."""

from decimal import Decimal

from app.agent import templates


def test_the_first_question_may_thank_the_brand_but_a_follow_up_does_not():
    first = templates.render(
        "ask", "en", first="Tomás", missing=["a go-live date"], total=Decimal("1800")
    )
    later = templates.render(
        "ask", "en", first="Tomás", missing=["a go-live date"], total=Decimal("1800"), followup=True
    )
    assert first.startswith("Thanks for reaching out")
    assert "Thanks" not in later and "$1,800" in later and "a go-live date" in later


def test_a_follow_up_never_repeats_the_previous_message_word_for_word():
    kw = dict(first="Tomás", missing=["a go-live date"], total=Decimal("1800"), followup=True)
    once = templates.render("ask", "en", **kw)
    again = templates.render("ask", "en", previous=once, **kw)
    assert again != once and "a go-live date" in again


def test_an_offer_template_says_what_the_total_buys():
    """'$900 in total' alone was read as the price of two Shorts."""
    text = templates.render(
        "offer", "en", first="Tomás", total=Decimal("900"), scope="YouTube Short"
    )
    assert "YouTube Short, $900 in total" in text
    assert templates.scope_text([(2, "YouTube Short"), (1, "Instagram Reel")]) == (
        "2 × YouTube Short + Instagram Reel"
    )


def test_spanish_follow_up_uses_voseo_and_dollars():
    text = templates.render(
        "ask", "es", first="Tomás", missing=["la fecha"], total=Decimal("1800"), followup=True
    )
    assert "USD 1.800" in text and "Gracias" not in text


def test_a_second_holding_message_acknowledges_instead_of_repeating():
    """Evaluator run (Postmates): two identical 'I'm checking this with Lucía' in a row."""
    first = templates.render("wait", "en", first="Lucía")
    more = templates.render("wait_more", "en", first="Lucía")
    assert first != more and "added that" in more
