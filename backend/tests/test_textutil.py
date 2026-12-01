from app.textutil import clean_deep, clean_text


def test_nul_is_stripped_everywhere_in_nested_data():
    assert clean_text("a\x00b") == "ab"
    data = {"q\x00": ["x\x00", {"n": ("y\x00", 3)}], "k": 1.5, "ok": None}
    assert clean_deep(data) == {"q": ["x", {"n": ("y", 3)}], "k": 1.5, "ok": None}
