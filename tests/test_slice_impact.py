"""Arbitration impact terms (vocabulary section 10): parsing, the arbitration-context rule, overlaps."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph

from navigator.slice.impact import ImpactMatcher, ImpactTerm, parse_terms, term_id
from navigator.slice.ontology import NAV, VOCAB

ROOT = Path(__file__).resolve().parents[1]
VOCAB_MD = ROOT / "data" / "vocabulary.md"


def _t(label, variants, codes=()):
    return ImpactTerm(term_id(label), label, "Limits on arbitration", "High", "", tuple(codes), tuple(variants))


M = ImpactMatcher([
    _t("pre-dispute arbitration agreement / mandatory arbitration",
       ["pre-dispute arbitration agreement", "mandatory arbitration"], ["A01"]),
    _t("civil penalty", ["civil penalty"], ["A14"]),
    _t("developer / deployer", ["developer", "deployer"]),
])


def test_needs_arbitration_in_the_same_provision():
    assert M.match("A developer is liable for a civil penalty.") == []
    assert [m.text for m in M.match("A developer shall not use mandatory arbitration.")] == ["developer", "mandatory arbitration"]


def test_title9_reference_counts_as_arbitration_context():
    assert [m.text for m in M.match("Chapter 1 of title 9, United States Code, does not bar a civil penalty.")] == ["civil penalty"]


def test_hyphens_plurals_and_case():
    ms = M.match("No predispute arbitration agreement... Pre-Dispute Arbitration Agreements are invalid.")
    assert [m.text for m in ms] == ["Pre-Dispute Arbitration Agreements"]  # "predispute" isn't a listed spelling


def test_vocabulary_section_10_parses():
    terms = {t.label: t for t in parse_terms(VOCAB_MD)}
    assert len(terms) >= 25
    assert terms["deepfake / synthetic (as evidence)"].variants == ("deepfake", "synthetic")  # note dropped
    assert terms["different state definitions of the same term"].variants == ()  # not wording
    assert terms["delegate / delegation of decision-making"].codes == ("H05", "C04")


@pytest.mark.skipif(not (ROOT / "ontology" / "vocab.ttl").exists(), reason="vocab.ttl not built")
def test_term_ids_match_vocab_ttl_nodes():
    g = Graph().parse(ROOT / "ontology" / "vocab.ttl")
    nodes = set(g.subjects(None, NAV.ArbitrationImpactTerm))
    assert {VOCAB[t.id] for t in parse_terms(VOCAB_MD)} == nodes
