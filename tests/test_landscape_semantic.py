"""Landscape answers, the router's new request types, and hybrid retrieval. A deterministic fake
embedder stands in for the model, so these run offline and fast."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app import llm, router, service
from navigator.slice import answer as A
from navigator.slice import landscape as LS
from navigator.slice import semantic as S
from navigator.slice.matcher import Matcher

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
MATCHER = Matcher.from_markdown(ROOT / "data" / "vocabulary.md")
BARE = SimpleNamespace(bills=[{"bill": "H.R. 9715"}], matcher=MATCHER)


class FakeEmbedder:
    """Bag-of-words vectors: texts sharing words are similar. Deterministic, no model."""
    name = "fake"

    def encode(self, texts, query=False):
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in S.words(t):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


def test_stage_from_latest_action():
    assert LS.stage("Referred to the Committee on the Judiciary.") == "Introduced"
    assert LS.stage("Ordered to be Reported in the Nature of a Substitute.") == "Reported by committee"
    assert LS.stage("Passed Senate without amendment by Unanimous Consent.") == "Passed one chamber"
    assert LS.stage("Presented to President.") == "Passed both chambers"
    assert LS.stage("Became Public Law No: 119-12.") == "Enacted"


@pytest.mark.parametrize("q,kind,subject", [
    ("Give me the landscape of data privacy", "landscape", "data privacy"),
    ("Summarize federal AI bills on hiring", "landscape", "hiring"),
    ("Which bills address AI in arbitration?", "lookup", "arbitration"),
    ("What's happening with deepfakes?", "landscape", "deepfake"),
    ("Summarize", "landscape", ""),
])
def test_router_types_and_subject_words(q, kind, subject):
    r = router.route(q, BARE)
    assert r["type"] == kind and r["subject_text"] == subject


def test_bare_summarize_asks_with_overall_choice_and_overall_flag():
    r = router.route("Summarize", BARE)
    assert r["choices"] == ["*"] and r["missing"].startswith("Summarize what?")
    o = router.route("Give me the overall federal landscape", BARE)
    assert o["overall"] and not o["missing"] and o["type"] == "landscape"


def test_weak_topic_match_offers_top_three(monkeypatch):
    sem = SimpleNamespace(t=S.Thresholds(topic_strong=0.9), topics_for=lambda *t: [("B01", .5), ("A04", .45), ("C02", .4)])
    r = router.route("Tell me about widget compliance", SimpleNamespace(**vars(BARE), semantic=sem))
    assert r["choices"] == ["B01", "A04", "C02"] and r["codes"] == []
    strong = SimpleNamespace(t=S.Thresholds(topic_strong=0.7, topic_margin=0.05),
                             topics_for=lambda *t: [("B01", .82), ("A04", .79), ("C02", .6)])
    r = router.route("Tell me about widget compliance", SimpleNamespace(**vars(BARE), semantic=strong))
    assert r["codes"] == ["B01", "A04"] and not r["choices"]


def test_chunks_cover_the_text_at_clause_ends():
    text = "First clause; " * 60 + "End."
    spans = S.chunks(text, 120)
    assert spans[0][0] == 0 and spans[-1][1] == len(text)
    assert all(text[e - 1] in ";." for _, e in spans[:-1])


def test_hybrid_search_finds_sections_by_words_and_meaning():
    secs = [("p1", "Employment decisions", "An employer may not use an automated decision system for hiring."),
            ("p2", "Deepfakes", "No person may distribute a materially deceptive deepfake of a candidate."),
            ("p3", "Privacy", "A covered entity shall protect personal data and data privacy of consumers.")]
    idx = S.SectionIndex.build(secs, FakeEmbedder())
    sem = S.Semantic(FakeEmbedder(), None, idx, S.Thresholds(section_dense=0.3, section_bm25=0.5))
    hits = sem.search("hiring")
    assert hits and hits[0].provision == "p1" and secs[0][2][hits[0].start:hits[0].end]
    assert sem.search("data privacy")[0].provision == "p3"
    assert sem.search("pizza recipe") == []


def test_topic_index_scores_by_best_text():
    tax = {"topics": [{"code": "B01", "title": "Consumer data", "definition": "personal data privacy"},
                      {"code": "E04", "title": "Courts", "definition": "arbitration and courts"}], "other_codes": []}
    labels = {"B01": {"label": "Data privacy", "synonyms": ["personal information", "tracking"]}}
    idx = S.TopicIndex.build(tax, labels, FakeEmbedder())
    top = idx.match(FakeEmbedder().encode(["personal information"], query=True), k=2)
    assert top[0][0] == "B01" and top[0][1] > top[1][1]


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


@needs_graph
def test_overall_landscape_is_cited_and_charted(state):
    r = service.ask(state, "Give me the overall federal landscape")
    labeled = {LS._bill_of(state.graph, p) for p in LS.scope_all(state.graph)}
    assert r["type"] == "landscape" and r["landscape"]["bills"] == len(labeled)  # bills with a topic label
    assert r["sentences"] and all(s["cites"] for s in r["sentences"])
    assert all(i in r["citations"] for s in r["sentences"] for i in s["cites"])  # every chip resolves
    ch = r["landscape"]
    assert ch["by_topic"] and sum(x["count"] for x in ch["by_chamber"]) == ch["bills"]
    assert set(ch["effect"]) == {"restrict", "enable", "restrictive", "enabling", "both"} and ch["top_bills"]


@needs_graph
def test_subject_landscape_uses_rule_codes(state):
    r = service.ask(state, "What's happening with AI in arbitration?")
    assert r["type"] == "landscape" and r["landscape"]["bills"] >= 1
    assert all(s["cites"] for s in r["sentences"])


@needs_graph
def test_bare_summarize_follow_up_has_overall_and_top_topics(state):
    r = service.ask(state, "Summarize")
    assert r["follow_up"] and r["choices"][0] == {"code": "*", "label": "Overall federal landscape"}
    assert len(r["choices"]) == 4


@needs_graph
def test_never_an_empty_answer(state):
    for q in ["Which bills address quantum basket weaving?", "Summarize", "Which states restrict AI?"]:
        r = service.ask(state, q)
        assert r["sentences"] or r["follow_up"] or r["notes"], q


@needs_graph
def test_landscape_template_fallback_is_cited(state):
    class Silent(llm.RuleProvider):
        def narrate(self, question, facts):
            return []
    templates = llm.RuleProvider(state)
    ans = A.ask("Give me the overall federal landscape", state, Silent(state),
                fallback=lambda f: templates.narrate("", f))
    assert ans.narration == "fallback" and ans.sentences and all(A.CITE.findall(s) for s in ans.sentences)
