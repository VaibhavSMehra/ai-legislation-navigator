"""The pyoxigraph copy answers the SPARQL templates exactly as rdflib does (the frozen public graph)."""

from __future__ import annotations

import gzip
from pathlib import Path

import pandas as pd
import pytest
from rdflib import Graph

from navigator.slice import queries as Q
from navigator.slice.ontology import NAV

FIXTURE = Path(__file__).parent / "fixtures" / "graph.public.ttl.gz"


@pytest.fixture(scope="module")
def graphs():
    data = gzip.open(FIXTURE, "rt", encoding="utf-8").read()
    plain, mirrored = Graph().parse(data=data, format="turtle"), Graph().parse(data=data, format="turtle")
    Q.use_store(mirrored, FIXTURE)
    return plain, mirrored


def _same(a: pd.DataFrame, b: pd.DataFrame) -> None:
    assert list(a.columns) == list(b.columns)
    key = lambda df: sorted(map(repr, df.astype(object).where(df.notna(), None).values.tolist()))  # noqa: E731
    assert key(a) == key(b)


def _subjects(g: Graph):
    codes = sorted({str(c).rsplit("/", 1)[-1] for c in g.objects(None, NAV.topic)})[:6]
    concepts = sorted({"vocab:" + str(c).rsplit("/", 1)[-1] for c in g.objects(None, NAV.concept)})[:6]
    terms = sorted({str(t) for t in g.objects(None, NAV.impactTerm)})[:4]
    jurs = sorted({str(j) for j in g.objects(None, NAV.jurisdictionCode)})
    return codes, concepts, terms, jurs


def test_the_mirror_is_used_and_can_be_turned_off(graphs, monkeypatch):
    plain, mirrored = graphs
    assert Q._store_for(plain) is None and Q._store_for(mirrored) is not None
    monkeypatch.setenv("QUERY_ENGINE", "rdflib")
    assert Q._store_for(mirrored) is None


def test_lookup_trend_comparison_and_impact_terms_match_rdflib(graphs):
    plain, mirrored = graphs
    codes, concepts, terms, jurs = _subjects(plain)
    assert codes and concepts and jurs
    a = Q.lookup(plain, jurs, topics=codes, concepts=concepts, impact_terms=terms)
    b = Q.lookup(mirrored, jurs, topics=codes, concepts=concepts, impact_terms=terms)
    assert len(a) > 0
    _same(a, b)
    sessions = sorted({str(s) for s in plain.objects(None, NAV.session)})
    # GROUP_CONCAT order is unspecified in SPARQL (and answer.py sorts it): compare the IDs as sets.
    concat = lambda df: df.assign(**{c: df[c].map(lambda s: " ".join(sorted(str(s).split())))  # noqa: E731
                                     for c in ("billIds", "provIds")})
    _same(concat(Q.trend(plain, jurs, sessions, codes)), concat(Q.trend(mirrored, jurs, sessions, codes)))
    bills = sorted({str(b) for b in plain.objects(None, NAV.nodeId) if str(b).count("/") == 3})[:3]
    _same(Q.comparison(plain, bills), Q.comparison(mirrored, bills))
    _same(Q.impact_terms(plain, all_terms=True), Q.impact_terms(mirrored, all_terms=True))
    _same(Q.impact_terms(plain, topics=codes), Q.impact_terms(mirrored, topics=codes))
