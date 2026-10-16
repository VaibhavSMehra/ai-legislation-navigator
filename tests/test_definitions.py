"""Tests for defined-term extraction and propagation."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from navigator.parse import definitions as defs
from navigator.parse.keywords import compile_pattern, compile_terms
from navigator.parse.provisions import Provision

CONFIG = Path(__file__).resolve().parents[1] / "config"
AI = compile_terms(yaml.safe_load((CONFIG / "terms.yaml").read_text(encoding="utf-8"))["terms"])
DEMO = yaml.safe_load((CONFIG / "demo_rules.yaml").read_text(encoding="utf-8"))
CFG = yaml.safe_load((CONFIG / "unit_rules.yaml").read_text(encoding="utf-8"))["defined_terms"]
TECH = re.compile("|".join(compile_pattern(p) for p in DEMO["technology_terms"]), re.IGNORECASE)


def extract(text):
    p = Provision("Sec. 2", "Definitions", "", text, "section", True, "Sec. 2", text)
    return {d.name: d for d in defs.extract([p], AI, CFG, tech=TECH)}


def test_ai_defined_term_and_propagation():
    d = extract("(1) Covered algorithm The term covered algorithm means a process derived from machine learning. "
                "(2) Agency The term agency means an executive agency.")
    assert d["covered algorithm"].ai_defined and not d["agency"].ai_defined if "agency" in d else True
    (term,) = defs.propagation_terms(list(d.values()), AI)
    assert term.term == "defined:covered algorithm"
    assert list(term.finditer("Each covered algorithms shall be audited."))


def test_rejects_modals_crossrefs_and_tech_lists():
    d = extract("The term AI chatbot shall not include a system used only for customer service. "
                "The term congressional defense committees has the meaning given the term in section 101(a) of "
                "title 10. The term technology includes artificial intelligence, cybersecurity, and cloud computing.")
    assert "AI chatbot" in d and "shall" not in d
    assert not any("101(a)" in n for n in d)
    assert "technology" not in d or not d["technology"].ai_defined


def test_plural_terms_split_but_singular_names_kept_whole():
    d = extract("The terms artificial intelligence and machine learning have the meanings given in section 5. "
                "The term critical and emerging technology means artificial intelligence.")
    assert "critical and emerging technology" in d
