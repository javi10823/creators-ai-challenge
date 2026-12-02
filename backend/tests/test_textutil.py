from app.textutil import clean_deep, clean_text


def test_nul_is_stripped_everywhere_in_nested_data():
    assert clean_text("a\x00b") == "ab"
    data = {"q\x00": ["x\x00", {"n": ("y\x00", 3)}], "k": 1.5, "ok": None}
    assert clean_deep(data) == {"q": ["x", {"n": ("y", 3)}], "k": 1.5, "ok": None}


def test_strip_emoji_removes_them_and_keeps_the_text():
    from app.textutil import forbids_emoji, strip_emoji

    assert strip_emoji("Love it! 🎉 The rate is $900 👍.") == "Love it! The rate is $900."
    assert strip_emoji("Sin emojis acá") == "Sin emojis acá"
    assert forbids_emoji("Direct and professional, dry humor, no emojis.")
    assert not forbids_emoji("Warm and upbeat, the occasional emoji.")


def test_offer_fallback_template_carries_the_card_total_in_the_brands_language():
    from decimal import Decimal

    from app.agent import templates

    en = templates.render("offer", "en", first="Lu", total=Decimal("2145.00"))
    es = templates.render("offer", "es", first="Lu", total=Decimal("2145.50"))
    assert "$2,145 in total" in en and "USD 2.145,50" in es
    assert "$" not in templates.render("offer", "en", first="Lu")  # no card, no number
