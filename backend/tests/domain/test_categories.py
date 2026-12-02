def test_a_broad_hardware_label_overlaps_an_active_gaming_peripherals_exclusivity():
    from app.domain.categories import lineage

    assert lineage("gaming peripherals") & lineage("hardware")
    assert lineage("gaming peripherals") & lineage("consumer electronics")
    assert not (lineage("gaming peripherals") & lineage("skincare"))
