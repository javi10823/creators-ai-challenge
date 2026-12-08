def test_a_broad_hardware_label_overlaps_an_active_gaming_peripherals_exclusivity():
    from app.domain.categories import lineage

    assert lineage("gaming peripherals") & lineage("hardware")
    assert lineage("gaming peripherals") & lineage("consumer electronics")
    assert not (lineage("gaming peripherals") & lineage("skincare"))


def test_a_food_delivery_app_is_a_known_category_not_fast_food():
    """Evaluator run (Postmates): 'food delivery app' was unknown, so it failed closed and went
    to the creator. It is in the vocabulary now, and it is not her blocked 'fast food'."""
    from app.domain.categories import lineage, vocabulary
    from app.domain.profile import LUCIA

    assert "food delivery apps" in vocabulary(LUCIA)
    assert not (lineage("food delivery apps") & lineage("fast food"))
