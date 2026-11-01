"""States step B: companions (Congress.gov "Identical bill", LegiScan "Same As"), official links,
AI summaries, TORF for new sections, and the parallel worker. No live calls, no model, no Stanza:
stubs stand in, and TORF uses the made-up constants of tests/test_torf.py.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from rdflib import Graph

from navigator.pipeline import enrich, worker
from navigator.pipeline import run as R
from navigator.pipeline.process import Processor
from navigator.pipeline.sources import federal as F
from navigator.pipeline.sources import legiscan as L
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore
from navigator.slice import graph_build, kg
from navigator.slice.ontology import NAV, iri
from navigator.torf import constants as K
from tests.test_pipeline_queue import AI_1, AI_2, CacheOnly, FakeClassifier, record
from tests.test_pipeline_run import FakeGraph, OneBill
from tests.test_torf import TEST, sent


# Companions -------------------------------------------------------------------------------------

def test_federal_identical_bills_become_companions():
    related = [{"congress": 119, "type": "S", "number": 3193, "relationshipDetails": [{"type": "Identical bill", "identifiedBy": "CRS"}]},
               {"congress": 119, "type": "HR", "number": 7, "relationshipDetails": [{"type": "Related bill"}]},
               {"congress": 119, "type": "HRES", "number": 9, "relationshipDetails": [{"type": "Identical bill"}]}]
    assert F.identical_bills(related) == ["us-fed/119/s/3193"]  # a resolution isn't a bill type we load


def test_legiscan_same_as_becomes_a_companion_in_the_same_state_and_session():
    assert L._sibling_key("us-ca/2025-2026/ab/7", "SB 123") == "us-ca/2025-2026/sb/123"
    assert L._sibling_key("us-ca/2025-2026/ab/7", "???") is None


@pytest.fixture()
def processed(tmp_path):
    st = State(tmp_path / "s.db")
    store = RecordStore(tmp_path / "r")
    a, b = record([AI_1, AI_2]), record([AI_1, AI_2])
    for r in (a, b):
        r["source"]["bill_text"] = "LegiScan getBillText doc_id 1"
    b["id"], b["bill"] = "us-ca/2025-2026/sb/9", "SB9"
    for s in b["sections"]:
        s["id"] = s["id"].replace("/ab/9/", "/sb/9/")
    b["version_id"] = b["versions"][0]["version_id"] = "us-ca/2025-2026/sb/9/v/1"
    a["companion_ids"], b["companion_ids"] = ["us-ca/2025-2026/sb/9"], ["us-ca/2025-2026/ab/9"]
    p = Processor(st, store)
    yield p.process(a)[0], p.process(b)[0]
    st.close()


def test_the_graph_links_companions_by_id_only_when_both_are_loaded(processed):
    a, b = processed
    g = Graph()
    kg.add_bill(g, a, {}, None, {"AB9": a["id"]})  # SB 9 not loaded yet: no link
    assert (iri(a["id"]), NAV.companionOf, iri(b["id"])) not in g
    kg.add_bill(g, b, {}, None, {"AB9": a["id"], "SB9": b["id"]})
    assert (iri(a["id"]), NAV.companionOf, iri(b["id"])) in g and (iri(b["id"]), NAV.companionOf, iri(a["id"])) in g


def test_state_official_links_use_the_legislatures_text_link():
    rec = {"jurisdiction": "US-WY", "session": "2026", "bill_type": "hb", "number": 1,
           "urls": {"official": "https://wyoleg.gov/Legislation/2026/HB0001", "official_text": "https://wyoleg.gov/HB0001.pdf"}}
    assert graph_build.bill_links(rec) == {"page": "https://wyoleg.gov/Legislation/2026/HB0001",
                                           "text": "https://wyoleg.gov/HB0001.pdf"}


# Summaries and TORF --------------------------------------------------------------------------------

class FakeTasks:
    calls = 0

    def __init__(self):
        self.summarized = []

    def summarize_bill(self, rec):
        self.summarized.append(rec["id"])
        return {"bill": rec["id"], "tagline": "Regulates automated decisions",
                "sentences": [{"text": "It requires disclosure.", "provisions": [rec["sections"][0]["id"]]}]}

    def extract(self, *a, **k):
        return None


def test_a_summary_waits_until_every_section_is_classified(processed):
    a, _ = processed
    t = FakeTasks()
    assert not enrich.summarize(t, a) and t.summarized == []
    for s in a["sections"]:
        s["classified"] = True
    assert enrich.summarize(t, a) and a["summary"]["tagline"] == "Regulates automated decisions"


def test_a_summary_that_repeats_taxonomy_wording_is_dropped(processed):
    from rdflib import Graph, Literal, URIRef
    from rdflib.namespace import SKOS
    a, _ = processed
    for s in a["sections"]:
        s["classified"] = True
    tax = Graph()
    tax.add((URIRef("urn:test:code"), SKOS.prefLabel, Literal("Regulates automated decisions")))
    assert not enrich.summarize(FakeTasks(), a, taxonomy=tax) and a["summary"] is None
    assert enrich.summarize(FakeTasks(), a, taxonomy=Graph()) and a["summary"]["tagline"]


class StubParser:
    identity = "stub parser"
    BRACKET = "(ROOT (S (NP (DT The) (NN agency)) (VP (MD shall) (VP (VB protect) (NP (NNS consumers)))) (. .)))"

    def __init__(self):
        self.parsed = 0

    def parse_many(self, texts):
        self.parsed += len(texts)
        return [[sent(self.BRACKET)[1]] for _ in texts]


def test_torf_scores_new_sections_once_and_merges_into_the_results(processed, tmp_path):
    a, _ = processed
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"run": {"parser": "old"}, "provisions": {"us-fed/119/hr/1/sec-2": {"kept": True}}}))
    up = enrich.TorfUpdater(path, parser=StubParser())
    up.C = K.from_dict(TEST)
    assert up.update(a) == 2 and up.update(a) == 0  # same text: not scored again
    up.save()
    res = json.loads(path.read_text())
    assert res["provisions"]["us-fed/119/hr/1/sec-2"] == {"kept": True}
    assert res["provisions"][a["sections"][0]["id"]]["text_sha256"] == a["sections"][0]["text_sha256"]
    assert res["run"]["parser"] == "stub parser" and res["run"]["constants_version"] == "test"


def test_torf_is_skipped_without_constants(processed, tmp_path, monkeypatch):
    monkeypatch.setenv("TORF", "off")
    up = enrich.TorfUpdater(tmp_path / "results.json")
    assert not up.enabled and up.update(processed[0]) == 0
    up.save()
    assert not (tmp_path / "results.json").exists()


# The parallel worker -------------------------------------------------------------------------------

class SlowClassifier(FakeClassifier):
    """Two at a time: records the most classifications seen running together, and each unit's context."""

    def __init__(self):
        super().__init__()
        self.lock, self.running, self.max_running, self.titles = threading.Lock(), 0, 0, []

    def classify(self, u):
        with self.lock:
            self.running += 1
            self.max_running = max(self.max_running, self.running)
            self.titles.append(self.context(u)["bill_title"])
        time.sleep(0.2)
        try:
            return super().classify(u)
        finally:
            with self.lock:
                self.running -= 1


def test_two_sections_of_one_bill_classified_in_parallel_both_keep_their_labels(tmp_path):
    with State(tmp_path / "s.db") as st:
        store = RecordStore(tmp_path / "r")
        Processor(st, store).process(record([AI_1, AI_2]))
        clf = SlowClassifier()
        r = worker.drain(st, store, clf, concurrency=2)
        assert r["done"] == 2 and clf.max_running == 2
        assert clf.titles == ["Automated decisions.", "Automated decisions."]
        saved = store.load("us-ca/2025-2026/ab/9")
        assert all(s["classified"] and s["labels"] for s in saved["sections"])  # neither write lost the other


def test_the_run_summarizes_and_scores_touched_bills(tmp_path):
    graph, tasks = FakeGraph(), FakeTasks()
    rec = record([AI_1, AI_2])

    class Torf:
        def __init__(self):
            self.seen = []

        enabled, updated = True, 0

        def update(self, r, deadline=None):
            self.seen.append(r["id"])
            return len(r["sections"])

        def backlog(self, store, deadline=None):
            return 0

        def remaining(self, store):
            return 0

        def save(self):
            pass

    torf = Torf()
    s = R.run(state_path=tmp_path / "s.db", store=RecordStore(tmp_path / "r"), logs=tmp_path / "logs", matcher=object(),
              semantic=False, graph=graph, classifier=FakeClassifier(), cached_classifier=CacheOnly(), tasks=tasks,
              make=lambda n, sess: OneBill(rec), torf_updater=torf, concurrency=2)
    assert s["summaries"] == 1 and s["torf_sections"] == 2 and torf.seen == [rec["id"]]
    assert graph.bills[rec["id"]]["summary"]["tagline"] == "Regulates automated decisions"


def test_torf_stops_at_its_deadline_and_leaves_the_rest(processed, tmp_path):
    a, _ = processed
    store = RecordStore(tmp_path / "store")
    store.save(a)
    up = enrich.TorfUpdater(tmp_path / "results.json", parser=StubParser())
    up.C = K.from_dict(TEST)
    assert up.update(a, deadline=time.monotonic() - 1) == 0  # already past the limit: nothing scored
    assert up.remaining(store) == 2
    assert up.backlog(store) == 2 and up.remaining(store) == 0
