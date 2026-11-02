"""What an answer says about the limits of the loaded bills: jurisdictions not loaded, words no
section uses, requirements no section meets, whether anything matching is law, companion bills,
and ranking/precision on long questions. Codes-only public graph, provider "none", TORF off."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import presentation as P
from app import router, service
from navigator.slice import answer as A
from navigator.slice import focus as F

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")


def test_stems_and_whole_words():
    assert F.stem("disclosure") == F.stem("disclosed") == F.stem("disclose")
    assert F.stem("patentability") == "patent"
    fo = F.Focus.build({"a": "The agency shall act promptly.", "b": "Each prompt to the model."})
    assert fo.covers("a", F.key_terms("prompt")) == [] and fo.covers("b", F.key_terms("prompts")) == ["prompts"]
    assert [w for _, w in F.key_terms("Can you find every federal law about patents?")] == ["patents"]
    assert F.requirement("Find every law requiring arbitrators to disclose the model used.") == \
        "arbitrators to disclose the model used"


def test_repeated_sentences_merge_their_cites():
    out = A.merge_repeats(["X is labeled A. [cite:p1]", "X is labeled A. [cite:p2]", "Y. [cite:p3]"])
    assert out == ["X is labeled A. [cite:p1] [cite:p2]", "Y. [cite:p3]"]


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")  # TORF off: conftest.py


def _bills(r):
    return {c["bill"] for c in r["citations"].values()}


@needs_graph
def test_state_not_loaded_falls_back_to_federal(state):
    r = service.ask(state, "Which California statutes address deepfake evidence in court?")
    assert r["findings"][0].startswith("California bills aren't loaded yet") and "closest U.S. federal" in r["findings"][0]
    assert r["sentences"] and all(s["cites"] for s in r["sentences"])


@needs_graph
def test_words_no_section_uses_are_said_plainly(state):
    r = service.ask(state, "Is there any rule on the patentability of an AI-assisted invention?")
    assert any("mentions patentability or invention" in f for f in r["findings"])
    assert len(P.build(state, r, 0.1)["cards"]) <= A.BROAD_KEEP


@needs_graph
def test_requirement_no_section_meets_and_law_status(state):
    r = service.ask(state, "Find every federal law requiring arbitrators to disclose the exact model and prompt "
                           "used whenever they use generative AI.")
    req = next(f for f in r["findings"] if f.startswith("No loaded bill section requires arbitrators"))
    assert "none mentions arbitrators, disclose, model and prompt together" in req and "closest, first below" in req
    assert any(f.startswith("Existing law: ") for f in r["findings"])  # it asks for a law: say what is law


@needs_graph
def test_screening_applicants_is_hiring(state):
    assert "hiring" in router.route("Can we use AI to screen job applicants?", state)["subject_text"].split()
    r = service.ask(state, "Can we use AI to screen job applicants?")
    assert not r["follow_up"] and r["sentences"] and "S. 4833" in _bills(r)


@needs_graph
def test_companion_bills_are_paired_and_counted_once(state):
    q = ("Are there House and Senate versions of the same federal AI bill? Compare their current text, sponsors, "
         "committee assignments, status, and important differences.")
    assert router.route(q, state)["type"] == "companions"
    r = service.ask(state, q)
    assert "91 distinct policy developments, not 96" in r["findings"][0]
    pair = [s for s in r["sentences"] if s["text"].startswith("H.R. 6266 and S. 3193 are the House and Senate versions")]
    assert pair and {c.split("/")[3] for c in pair[0]["cites"]} == {"6266", "3193"}  # cites both bills
    assert any("word for word" in s["text"] for s in r["sentences"])
    view = P.build(state, r, 0.1)
    assert next(c for c in view["cards"] if c["bill"] == "H.R. 6266")["companions"] == ["S. 3193"]


@needs_graph
def test_comparing_companions_says_they_are_one_development(state):
    r = service.ask(state, "Compare H.R. 6266 and S. 3193")
    assert any("one policy development" in f for f in r["findings"])


@needs_graph
def test_landscape_counts_companion_pairs_once(state):
    r = service.ask(state, "Give me the overall landscape")
    assert "distinct policy developments" in r["sentences"][0]["text"]


@needs_graph
@pytest.mark.parametrize("q", ["Colorado landscape", "What does Hawaii propose on artificial intelligence?",
                               "What is happening in Texas?"])
def test_a_place_with_no_subject_is_that_places_overall_landscape(state, q):
    r = router.route(q, state)
    assert (r["type"], r["overall"], r["choices"], r["missing"]) == ("landscape", True, [], "")


@needs_graph
def test_a_place_with_a_subject_still_looks_the_subject_up(state):
    r = router.route("Which Colorado bills cover deepfakes?", state)
    assert r["type"] == "lookup" and not r["overall"] and r["keywords"]


@needs_graph
def test_the_overall_landscape_counts_only_the_places_asked_about(state):
    from navigator.slice import landscape as LS
    every = LS.scope_all(state.graph)
    assert every and LS.scope_all(state.graph, ["US-federal"]) == every
    assert LS.scope_all(state.graph, ["US-CO"]) == []


@needs_graph
@pytest.mark.parametrize("q", ["compare testing in Colorado and California", "Compare Texas and California on AI in hiring",
                               "Compare Colorado and California"])
def test_two_places_and_no_bills_compare_the_places(state, q):
    r = router.route(q, state)
    assert r["type"] == "comparison" and r["compare_places"] and not r["choices"] and not r["missing"]


@needs_graph
def test_two_bills_still_compare_the_bills(state):
    r = router.route("Compare H.R. 6266 and S. 3193", state)
    assert r["type"] == "comparison" and not r["compare_places"]


def test_state_bills_are_labeled_with_their_state(tmp_path):
    from rdflib import Graph, Literal, URIRef
    from rdflib.namespace import RDF, RDFS
    from navigator.slice import queries as Q
    from navigator.slice.ontology import NAV
    g = Graph()
    for bid, code, label in (("us-ca/2025-2026/sb/894", "US-CA", "SB894"), ("us-fed/119/hr/1", "US-federal", "H.R. 1"),
                             ("us-co/2026/hb/1468", "US-CO", "CO HB 1468")):
        b, j = URIRef(f"urn:t:{bid}"), URIRef(f"urn:t:j:{code}")
        g.add((b, RDF.type, NAV.Bill)); g.add((b, RDFS.label, Literal(label)))  # noqa: E702
        g.add((b, NAV.hasJurisdiction, j)); g.add((j, NAV.jurisdictionCode, Literal(code)))  # noqa: E702
    path = tmp_path / "g.ttl"
    g.serialize(path, format="turtle")
    Q.use_store(g, path)
    Q.relabel(g, service.state_bill_labels(g))
    assert sorted(str(o) for o in g.objects(None, RDFS.label)) == ["CA SB 894", "CO HB 1468", "H.R. 1"]
    rows = Q._STORES[g].query("SELECT ?l WHERE { ?b <http://www.w3.org/2000/01/rdf-schema#label> ?l }")
    assert sorted(r["l"].value for r in rows) == ["CA SB 894", "CO HB 1468", "H.R. 1"]  # the query copy too


@needs_graph
def test_compare_is_the_request_not_the_subject(state):
    assert "compar" not in router.route("compare testing in Colorado and California", state)["subject_text"]
