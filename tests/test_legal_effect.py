"""Tests for the rule-based legal-effect tagger (uncalibrated; these check the rules, not accuracy)."""

from __future__ import annotations

from pathlib import Path

import yaml

from navigator.parse.keywords import compile_terms
from navigator.parse.provisions import Provision
from navigator.tagging.legal_effect import Lexicon, tag

CONFIG = Path(__file__).resolve().parents[1] / "config"
LEX = Lexicon.from_yaml(CONFIG / "legal_effect_lexicon.yaml")
AI = compile_terms(yaml.safe_load((CONFIG / "terms.yaml").read_text(encoding="utf-8"))["terms"])


def prov(text, heading="", subheading="", kind="subsection"):
    return Provision("Sec. 1(a)", heading, subheading, text, kind, False)


def words(text):
    return [(m.category, m.word) for m in LEX.find(text)]


def test_negated_modals_beat_bare_modals():
    assert words("A person shall not deploy") == [("restrictive", "shall not")]
    assert words("The agency may not use") == [("restrictive", "may not")]


def test_appropriate_only_counts_as_appropriations():
    assert words("to the appropriate committees of Congress, as appropriate") == []
    assert words("There is authorized to be appropriated $5,000,000") == [("generative", "is authorized to be appropriated")]


def test_may_rule():
    assert words("as the Secretary may determine") == []
    assert words("such sums as may be necessary") == []
    assert words("not later than May 1, 2026") == []  # the month
    assert words("The Secretary may award grants") == [("generative", "may"), ("generative", "grants")]


def test_directions():
    assert tag(prov("A developer shall not deploy an AI system."), LEX, AI)["direction"] == "restrictive"
    assert tag(prov("Section 4 of the AI Act is repealed."), LEX, AI)["direction"] == "restrictive"
    assert tag(prov("The Comptroller General shall conduct a study on AI and submit a report."), LEX, AI)["direction"] == "studies"
    assert tag(prov("The Secretary shall establish an AI testbed program."), LEX, AI)["direction"] == "enabling"
    assert tag(prov("Each agency shall designate a chief AI officer."), LEX, AI)["direction"] == "none"


def test_non_binding_context_is_not_operative():
    findings = tag(prov("AI systems shall transform the economy.", heading="Findings"), LEX, AI)
    assert findings["operative"] is False and findings["direction"] == "none"
    sense = tag(prov("It is the sense of Congress that AI developers should be accountable."), LEX, AI)
    assert sense["operative"] is False
    whereas = tag(prov("Whereas AI shall be safe;", kind="whereas"), LEX, AI)
    assert whereas["operative"] is False


def test_definition_only_is_not_operative():
    t = tag(prov("The term artificial intelligence means a machine-based system."), LEX, AI)
    assert t["operative"] is False and t["effect_words"] == {"clarificative": ["means"]}


def test_ai_term_in_heading_counts_and_non_ai_is_skipped():
    assert tag(prov("The Secretary shall issue guidance.", heading="Artificial intelligence guidance"), LEX, AI)
    assert tag(prov("The Secretary shall issue guidance on wetlands."), LEX, AI) is None


def test_quote_is_verbatim_and_prefers_ai_clause():
    text = "The Secretary shall publish a notice. No person shall not... ; A covered entity may not deploy an AI system for hiring."
    t = tag(prov(text), LEX, AI)
    assert t["quote"] in text and "AI system" in t["quote"]


def test_definitions_provisions_are_not_operative():
    p = Provision("Sec. 2", "Definitions", "", "The term AI grant means a grant under section 5.", "section", True)
    assert tag(p, LEX, AI)["operative"] is False
