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
