""""How do bills define X?" answers quote the definition sentences themselves (no model, tiny graph)."""

from __future__ import annotations

from types import SimpleNamespace

from rdflib import RDF, RDFS, Graph, Literal

from navigator.slice import answer as A
from navigator.slice.ontology import NAV, iri

TEXTS = {
    "us-ca/2025-2026/sb/1/sec-1": 'As used in this act: (a) "Artificial intelligence" means an engineered or '
                                  'machine-based system that can infer from input how to generate outputs. (b) "Person" means a person.',
    "us-tx/2025-2026/hb/2/sec-3": 'In this chapter, "artificial intelligence system" means any machine-based system; '
                                  '"deployer" means a person.',
    "us-oh/2025-2026/hb/3/sec-9": "The commission shall regulate water and gas utilities and may use AI tools.",
    "us-ca/2025-2026/ab/4/sec-2": '"Deepfake" means synthetic media depicting a real person.',
}


def ctx():
    g, bills = Graph(), []
    for pid, text in TEXTS.items():
        bill = "/".join(pid.split("/")[:4])
        p, b = iri(pid), iri(bill)
        g.add((p, RDF.type, NAV.Provision))
        g.add((p, NAV.nodeId, Literal(pid)))
        g.add((p, NAV.text, Literal(text)))
        g.add((p, NAV.partOf, b))
        g.add((p, NAV.sectionLabel, Literal("Sec. " + pid.rsplit("-", 1)[1])))
        g.add((b, RDFS.label, Literal(bill.split("/")[2].upper() + " " + bill.split("/")[3])))
        g.add((b, NAV.nodeId, Literal(bill)))
        bills.append({"id": bill, "jurisdiction": "US-" + pid[3:5].upper()})
    return SimpleNamespace(graph=g, bills=bills)


def answer():
    return A.Answer("q", {"type": "lookup"})


def test_the_term_is_read_from_the_question():
    assert A._definition_term("How do bills define artificial intelligence?") == "artificial intelligence"
    assert A._definition_term("What is the definition of AI?") == "artificial intelligence"
    assert A._definition_term('How is "deepfake" defined in state law?') == "deepfake"
    assert A._definition_term("How is AI defined in state bills?") == "artificial intelligence"
    assert A._definition_term("How do states define it?") == "artificial intelligence"
    assert A._definition_term("What is the definition of deepfake?") == "deepfake"
    assert A._definition_term("Which bills ban deepfakes?") == ""


def test_definitions_quote_the_defining_sentence_and_drop_loose_matches():
    ans = answer()
    ans.citations["us-oh/2025-2026/hb/3/sec-9"] = {"fact": "loosely related"}
    assert A._definitions(ans, ctx(), "How do bills define artificial intelligence?", None)
    assert set(ans.citations) == {"us-ca/2025-2026/sb/1/sec-1", "us-tx/2025-2026/hb/2/sec-3"}
    ca = ans.citations["us-ca/2025-2026/sb/1/sec-1"]
    assert ca["quote"].startswith('"Artificial intelligence" means') and ca["quote"].endswith("outputs.")
    assert TEXTS["us-ca/2025-2026/sb/1/sec-1"][ca["start"]:ca["end"]] == ca["quote"]
    assert ans.citations["us-tx/2025-2026/hb/2/sec-3"]["quote"].endswith("machine-based system;")


def test_definitions_respect_the_places_searched_and_other_terms():
    ans = answer()
    assert A._definitions(ans, ctx(), "How does Texas define artificial intelligence?", ["US-TX"])
    assert list(ans.citations) == ["us-tx/2025-2026/hb/2/sec-3"]
    ans = answer()
    assert A._definitions(ans, ctx(), "What is the definition of deepfake?", None)
    assert list(ans.citations) == ["us-ca/2025-2026/ab/4/sec-2"]
    assert not A._definitions(answer(), ctx(), "What is the definition of quantum annealing?", None)
