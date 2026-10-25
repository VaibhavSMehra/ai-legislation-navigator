"""One test per SPARQL template, plus ontology versions and SHACL, on the slice graph.

If the ontology changes, these show exactly which template broke. Skipped where the local,
gitignored inputs (data/bills, ontology/aaa_codes.ttl) haven't been generated.
"""

from __future__ import annotations

import pytest

from navigator.slice import context
from navigator.slice import ontology as onto
from navigator.slice import queries as Q

ROOT = context.ROOT
needs_data = pytest.mark.skipif(
    not (ROOT / "data" / "bills").exists() or not (ROOT / "ontology" / "aaa_codes.ttl").exists(),
    reason="slice data not generated (scripts/slice_prep.py export-bills, slice_build.py ontology)")


@pytest.fixture(scope="module")
def ctx():
    return context.load()


@pytest.mark.parametrize("name,prefix", [("nav.ttl", "nav "), ("vocab.ttl", "vocab "), ("shapes.ttl", "shapes ")])
def test_ontology_files_carry_a_version(name, prefix):
    assert onto.version_of(ROOT / "ontology" / name).startswith(prefix)


@needs_data
def test_shacl_conforms(ctx):
    from pyshacl import validate
    conforms, _, text = validate(ctx.graph, shacl_graph=str(ROOT / "ontology" / "shapes.ttl"), inference="rdfs")
    assert conforms, text[:2000]


@needs_data
def test_jurisdictions_come_from_the_data(ctx):
    assert ctx.jurisdictions == sorted({b["jurisdiction"] for b in ctx.bills})
    assert Q.lookup(ctx.graph, ["US-CA"], topics=["H05"]).empty  # not loaded: empty, not an error


@needs_data
def test_lookup_by_topic_with_citation(ctx):
    df = Q.lookup(ctx.graph, ctx.jurisdictions, topics=["H05", "H06"])
    row = df[df.billId == "us-fed/119/hr/9715"].iloc[0]
    assert row.provId == "us-fed/119/hr/9715/sec-2" and row.code.endswith("/H05")
    assert row.status in ("accepted", "pending_review") and bool(row.onBoundary)
    text = next(s["text"] for b in ctx.bills for s in b["sections"] if s["id"] == row.provId)
    assert text[int(row.start):int(row.end)] == row.quote  # the citation points at the exact words


@needs_data
def test_lookup_cluster_expands_to_its_topics(ctx):
    df = Q.lookup(ctx.graph, ctx.jurisdictions, topics=["H"])
    assert not df.empty and all(str(c).rsplit("/", 1)[1].startswith("H") for c in df.code)


@needs_data
def test_lookup_by_vocabulary_concept(ctx):
    df = Q.lookup(ctx.graph, ctx.jurisdictions, concepts=["vocab:deepfake"])
    assert "S. 4855" in set(df.billLabel) and all("deep" in q.lower() for q in df["quote"])


@needs_data
def test_impact_terms_all_or_by_code_area(ctx):
    every = Q.impact_terms(ctx.graph, all_terms=True)
    assert len(every) >= 25
    by_a = set(Q.impact_terms(ctx.graph, topics=["A"]).label)  # cluster A reaches A01 and A14 terms
    assert "private right of action" in by_a and "draft award / AI-assisted drafting" not in by_a
    assert Q.impact_terms(ctx.graph).empty


@needs_data
def test_lookup_by_arbitration_impact_term(ctx):
    terms = Q.impact_terms(ctx.graph, all_terms=True)
    df = Q.lookup(ctx.graph, ctx.jurisdictions, impact_terms=[str(t) for t in terms.term])
    assert set(df.matchedBy) == {"impact"}
    assert {"H.R. 4640", "H.R. 8229", "S. 1792"} <= set(df.billLabel)  # FAA-override / non-waivable bills
    row = df[df.billLabel == "H.R. 4640"].iloc[0]
    text = next(s["text"] for b in ctx.bills for s in b["sections"] if s["id"] == row.provId)
    assert text[int(row.start):int(row.end)] == row.quote


@needs_data
def test_comparison_of_companion_bills(ctx):
    df = Q.comparison(ctx.graph, ["us-fed/119/hr/6266", "us-fed/119/s/3193"])
    topics = df[df.kind == "topic"].groupby("billLabel")["value"].apply(set)
    assert topics["H.R. 6266"] == topics["S. 3193"]  # identical text, identical labels
    assert set(df.kind) >= {"topic", "deontic"}


@needs_data
def test_trend_by_month_within_session(ctx):
    df = Q.trend(ctx.graph, ctx.jurisdictions, ["119"], ["H"])
    assert not df.empty and list(df.month) == sorted(df.month)
    assert all(m[:4] in ("2025", "2026") for m in df.month)  # 119th Congress
