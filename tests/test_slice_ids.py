"""Node IDs are namespaced by jurisdiction and stable."""

from __future__ import annotations

from navigator.slice import ids


def test_bill_version_section_ids():
    b = ids.bill_id("us-fed", 119, "HR", 1234)
    assert b == "us-fed/119/hr/1234"
    assert ids.version_id(b, "IH") == "us-fed/119/hr/1234/v/ih"
    assert ids.section_ids(b, [(3, "Sec. 5")]) == {3: "us-fed/119/hr/1234/sec-5"}


def test_section_slugs():
    assert ids.section_slug("Sec. 5(b)", 0) == "sec-5b"
    assert ids.section_slug("Div. A, Sec. 1541", 0) == "div-a/sec-1541"
    assert ids.section_slug("Sec. ", 7) == "sec-i7"
    assert ids.section_slug("Preamble ¶2", 0) == "preamble-2"
    assert ids.section_slug("Approp.: Department of Defense", 9) == "part-i9"


def test_repeated_labels_stay_unique_and_states_never_collide():
    got = ids.section_ids("us-fed/119/hr/1", [(4, "Sec. 101"), (9, "Sec. 101")])
    assert got == {4: "us-fed/119/hr/1/sec-101", 9: "us-fed/119/hr/1/sec-101~9"}
    assert ids.bill_id("us-ca", "2025", "sb", 574) != ids.bill_id("us-fed", 119, "s", 574)
