"""Tests for vertical-slice data prep helpers."""

from __future__ import annotations

from navigator.slice import arbitration as arb
from navigator.slice.export import quote_span
from navigator.slice.vocabulary import variants


def test_title9_and_adr_patterns():
    hit = arb.find("Chapter 1 of title 9, United States Code, is amended; see 9 U.S.C. 2. A party to an arbitration may use AI.")
    assert len(hit["title9"]) == 2 and hit["adr"] == ["arbitration"]
    hit = arb.find("Notwithstanding the Federal Arbitration Act, a mediator shall")
    assert hit["adr"] == ["arbitration", "mediator"] and hit["title9"] == ["Federal Arbitration Act"]
    assert arb.find("take effect immediately at an intermediate stage") == {"title9": [], "adr": [], "adr_count": 0}


def test_sentence_cooccurrence():
    text = "An arbitrator may use artificial intelligence. The Secretary shall report."
    sents = [(0, 46), (47, len(text))]
    s = text.index("artificial")
    assert arb.sentence_cooccurs(text, sents, [(s, s + 23)]) == ["An arbitrator may use artificial intelligence."]


def test_vocabulary_variants():
    assert variants("AI / A.I.") == ["AI", "A.I"]
    assert variants("AI-enabled, AI-powered, AI-driven") == ["AI-enabled", "AI-powered", "AI-driven"]
    assert variants("inference (computing sense)") == ["inference"]
    assert variants("gait, voice or iris recognition") == ["gait recognition", "voice recognition", "iris recognition"]
    assert variants("synthetic image, synthetic audio") == ["synthetic image", "synthetic audio"]


def test_quote_span_tolerates_spacing_and_punctuation():
    text = "(d) Limitation Generative artificial intelligence may not be used in any arbitration under this title."
    s, e = quote_span("Generative artificial intelligence may not be used in any arbitration", text)
    assert text[s:e] == "Generative artificial intelligence may not be used in any arbitration"
    assert quote_span("text that is not there at all", text) is None
