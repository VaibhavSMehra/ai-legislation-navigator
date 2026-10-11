"""Tests for keyword matching and bill text extraction."""

from __future__ import annotations

from pathlib import Path

import yaml

from navigator.parse import text as bill_text
from navigator.parse.keywords import compile_terms, match_counts

TERMS_YAML = Path(__file__).resolve().parents[1] / "config" / "terms.yaml"


def terms():
    return compile_terms(yaml.safe_load(TERMS_YAML.read_text(encoding="utf-8"))["terms"])


def matched(text: str) -> set[str]:
    return set(match_counts(text, terms()))


def test_ai_is_case_sensitive_and_word_bounded():
    assert "AI" in matched("The Secretary shall study AI systems.")
    assert "AI" in matched("AI-generated content")
    assert "AI" in matched("use of A.I. tools")
    assert "AI" not in matched("He SAID the MAIN road was closed.")
    assert "AI" not in matched("ai lowercase, Ai mixed case, and AIDS.")


def test_phrases_are_case_insensitive_and_whitespace_tolerant():
    assert "artificial intelligence" in matched("ARTIFICIAL INTELLIGENCE")
    assert "artificial intelligence" in matched("Artificial\n   Intelligence Act")
    assert "artificial intelligence" not in matched("artificial intelligences")


def test_prefix_patterns_and_variants():
    assert "deepfake" in matched("intimate deepfakes")
    assert "deepfake" in matched("a deep-fake video")
    assert "digital replica" in matched("Digital Replicas Act")
    assert "large language model" in matched("large language models")
    assert "chatbot" in matched("companion chatbots")


def test_exact_words_do_not_overmatch():
    assert "algorithmic" not in matched("an algorithm")
    assert "generative" not in matched("to generate revenue")


def test_full_text_keeps_adjacent_elements_apart():
    xml = b"<bill><section><header>Agency</header><text>The term AI means</text></section></bill>"
    text = bill_text.full_text(bill_text.parse(xml))
    assert "Agency The term AI means" == text
    assert "AI" in matched(text)


def test_title_prefers_dublin_core():
    xml = (
        b'<bill xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>DC Title</dc:title></metadata>'
        b"<form><official-title>Official</official-title></form></bill>"
    )
    assert bill_text.title(bill_text.parse(xml)) == "DC Title"


def test_title_strips_citation_prefix():
    for prefix in ("119 HR 4873 IH: ", "119 S3774 IS: ", "119 H.RES. 12 IH: ", "S1071 ENR: "):
        xml = f'<bill xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{prefix}Protect Act</dc:title></bill>'
        assert bill_text.title(bill_text.parse(xml.encode())) == "Protect Act"


def test_ai_an_is_excluded():
    assert "AI" not in matched("American Indian/Alaska Native (AI/AN) children")
    assert "AI" in matched("AI/AN programs and AI systems")
