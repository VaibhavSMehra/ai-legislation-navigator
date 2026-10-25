"""Official bill link resolvers and text-fragment deep links."""

from __future__ import annotations

from navigator.sources.urls import deep_link, official_urls, ordinal


def test_federal_bill_pages():
    assert official_urls("US-federal", "119", "hr", 9715) == {
        "page": "https://www.congress.gov/bill/119th-congress/house-bill/9715",
        "text": "https://www.congress.gov/bill/119th-congress/house-bill/9715/text"}
    assert official_urls("US-federal", "119", "sjres", "12")["page"].endswith("/119th-congress/senate-joint-resolution/12")


def test_ordinals():
    assert [ordinal(n) for n in (101, 102, 103, 111, 112, 113, 119, 121)] == \
        ["101st", "102nd", "103rd", "111th", "112th", "113th", "119th", "121st"]


def test_california_bill_pages():
    u = official_urls("US-CA", "2025-2026", "sb", 574)
    assert u["page"] == "https://leginfo.legislature.ca.gov/faces/billNavClient.xhtml?bill_id=202520260SB574"
    assert u["text"].endswith("billTextClient.xhtml?bill_id=202520260SB574")


def test_unresolvable_returns_none_never_a_guess():
    assert official_urls("US-NY", "2025", "s", 1) is None  # no resolver yet
    assert official_urls("US-federal", "119", "amendment", 3) is None
    assert official_urls("US-CA", "2025", "sb", 574) is None  # session must be a year range
    assert deep_link(None, "anything") is None


def test_deep_link_encodes_first_words():
    url = deep_link("https://www.congress.gov/bill/119th-congress/house-bill/9715/text",
                    "a party to an arbitration may use artificial intelligence for— (1) the purpose")
    assert url.endswith("#:~:text=a%20party%20to%20an%20arbitration%20may%20use%20artificial")
    assert deep_link("https://x.gov/a#old", "Sec. 2, comma & dash-word") == "https://x.gov/a#:~:text=Sec.%202%2C%20comma%20%26%20dash%2Dword"
