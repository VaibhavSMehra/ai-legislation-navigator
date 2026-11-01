"""The app graph build: codes-only public copy, hand-written readings, official links, URL checks."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
from rdflib import RDF, SKOS, Graph, Literal

from navigator.slice import graph_build, public
from navigator.slice.ontology import AAA, NAV, iri

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"


def _tiny_taxonomy() -> Graph:
    g = Graph()
    g.add((AAA.H, RDF.type, NAV.Cluster))
    g.add((AAA.H, SKOS.prefLabel, Literal("Courts and dispute resolution")))
    g.add((AAA.H05, RDF.type, NAV.Topic))
    g.add((AAA.H05, SKOS.notation, Literal("H05")))
    g.add((AAA.H05, SKOS.broader, AAA.H))
    g.add((AAA.H05, SKOS.prefLabel, Literal("A confidential topic title")))
    g.add((AAA.H05, SKOS.definition, Literal("A confidential definition sentence.")))
    return g


def test_strip_keeps_code_structure_and_drops_text():
    g = _tiny_taxonomy()
    a = iri("x/sec-1/topic/H05")
    g.add((a, NAV.claimedQuote, Literal("A confidential definition sentence.")))  # model echoed the codebook
    g.add((a, NAV.topic, AAA.H05))
    pub = public.strip_taxonomy(g)
    assert (AAA.H05, SKOS.notation, Literal("H05")) in pub and (AAA.H05, SKOS.broader, AAA.H) in pub
    assert (AAA.H05, RDF.type, NAV.Topic) in pub and (a, NAV.topic, AAA.H05) in pub
    assert not list(pub.objects(AAA.H05, SKOS.prefLabel)) and not list(pub.objects(a, NAV.claimedQuote))
    assert public.leaks(pub, _tiny_taxonomy()) == []
    assert public.leaks(g, _tiny_taxonomy()) == ["A confidential definition sentence.",
                                                 "A confidential topic title", "Courts and dispute resolution"]


@pytest.mark.skipif(not PUBLIC.exists() or not (ROOT / "ontology" / "aaa_codes.ttl").exists(),
                    reason="public graph or taxonomy not built")
def test_committed_public_graph_has_no_taxonomy_text():
    with gzip.open(PUBLIC, "rt", encoding="utf-8") as f:
        pub = Graph().parse(data=f.read(), format="turtle")
    assert public.leaks(pub, Graph().parse(ROOT / "ontology" / "aaa_codes.ttl")) == []
    assert not list(pub.subject_objects(SKOS.prefLabel)) or all(
        not str(s).startswith(str(AAA)) for s, _ in pub.subject_objects(SKOS.prefLabel))


def test_reading_anchors_must_be_verbatim(tmp_path):
    bills = [{"sections": [{"id": "p1", "text": "A party may use AI for such other purpose as needed."}]}]
    fx = tmp_path / "r.json"
    fx.write_text(json.dumps({"records": [{"provision": "p1", "readings": [
        {"label": "A", "text": "t", "anchor": "such other purpose"}]}]}), encoding="utf-8")
    rec = graph_build.reading_records(fx, bills)[0]
    r = rec["readings"][0]
    assert rec["text"][r["start"]:r["end"]] == "such other purpose"
    fx.write_text(json.dumps({"records": [{"provision": "p1", "readings": [
        {"label": "A", "text": "t", "anchor": "not in the text"}]}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        graph_build.reading_records(fx, bills)


def test_bill_links_prefer_the_record_and_never_guess():
    b = {"jurisdiction": "US-federal", "session": "119", "bill_type": "hr", "number": 9715,
         "urls": {"congress_gov": "https://www.congress.gov/bill/119th-congress/house-bill/9715"}}
    assert graph_build.bill_links(b)["text"].endswith("/house-bill/9715/text")
    assert graph_build.bill_links({**b, "urls": {}})["page"].endswith("/house-bill/9715")
    assert graph_build.bill_links({**b, "jurisdiction": "US-NY", "urls": {}}) is None


class _Resp:
    status_code = 200


class _Http:
    def __init__(self):
        self.calls = []

    def get(self, url, **_):
        self.calls.append(url)
        return _Resp()


def test_each_url_is_requested_once(tmp_path):
    http, cache = _Http(), tmp_path / "checks.json"
    out = graph_build.check_urls(["https://a.gov", "https://a.gov", "https://b.gov"], cache, http=http)
    assert http.calls == ["https://a.gov", "https://b.gov"] and out["https://a.gov"]["status"] == "200"
    graph_build.check_urls(["https://a.gov"], cache, http=http)  # cached: no new request
    assert len(http.calls) == 2


@pytest.mark.skipif(not (ROOT / "tests" / "fixtures" / "graph.public.ttl.gz").exists(), reason="public graph not built")
def test_headline_topic_required_only_with_an_accepted_label():
    """shapes 0.4.0: a bill with no accepted label may lack a headline; one with an accepted label may not."""
    from pyshacl import validate
    with gzip.open(ROOT / "tests" / "fixtures" / "graph.public.ttl.gz", "rt", encoding="utf-8") as f:
        g = Graph().parse(data=f.read(), format="turtle")
    shapes = Graph().parse(ROOT / "ontology" / "shapes.ttl", format="turtle")
    assert validate(g, shacl_graph=shapes)[0]
    g.remove((iri("us-fed/119/hr/9715"), NAV.headlineTopic, None))
    ok, _, text = validate(g, shacl_graph=shapes)
    assert not ok and "needs a headline topic" in text
