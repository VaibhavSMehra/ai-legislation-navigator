"""Demo fixes (Nov 8 audit): a bill names its primary sponsor, a title ending in a period reads
cleanly in the record sentence, and the landscape says its effect counts are sections, not bills."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from navigator.slice import bills as B

ROOT = Path(__file__).resolve().parents[1]


def test_sponsors_follow_the_record_order(tmp_path, monkeypatch):
    rec = {"sponsors": ["Tom Umberg", "Alexandra Macedo"]}
    (tmp_path / "us-ca__2025-2026__sb__574.json").write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(B, "RECORDS", tmp_path)
    B._record_sponsors.cache_clear()
    try:
        # the graph hands them back in any order; the primary sponsor still comes first
        assert B.sponsors_in_order("us-ca/2025-2026/sb/574", ["Alexandra Macedo", "Tom Umberg"]) == \
            ["Tom Umberg", "Alexandra Macedo"]
        # no record: alphabetical, so the first-named sponsor is the same on every run
        assert B.sponsors_in_order("us-ca/2025-2026/sb/1", ["Zed", "Amy"]) == ["Amy", "Zed"]
    finally:
        B._record_sponsors.cache_clear()


def test_record_sentence_drops_the_titles_own_period():
    p = {"bill": "CA SB 574", "title": "Attorneys, arbitrators, judicial officers, and alternative resolution providers.",
         "chamber": "Senate", "introduced": "2025-02-20", "sponsors": ["Tom Umberg"], "committees": [],
         "stage": "Enacted", "summary": None, "versions": [],
         "provisions": [{"id": "us-ca/2025-2026/sb/574/sec-1", "section": "Sec. 1"}]}
    text = B.blurb(p)[0]["text"]
    assert "providers., " not in text and "providers, was introduced" in text
    assert "by Tom Umberg" in text


def test_landscape_says_effect_counts_are_sections_not_bills():
    jsx = (ROOT / "public" / "elements" / "Landscape.jsx").read_text(encoding="utf-8")
    assert 'label="Restrictive only"' in jsx and 'label="Enabling only"' in jsx
    assert "These are sections, not bills" in jsx and "{EFFECT_NOTE}" in jsx


def test_arbitration_starter_asks_about_sb_574():
    starters = yaml.safe_load((ROOT / "config" / "suggestions.yaml").read_text(encoding="utf-8"))
    arb = next(s for s in starters if s["label"] == "AI and arbitration")
    assert arb["message"] == "Explain CA SB 574 in plain English"


def test_landing_page_counts_all_bills_not_only_federal():
    js = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
    assert "<span>Federal bills</span>" not in js and '<b data-n="bills">0</b><span>Bills</span>' in js
    assert "Congress and the states" in js
