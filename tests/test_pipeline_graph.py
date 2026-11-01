"""Pipeline step 5: the persistent graph (pyoxigraph, one named graph per bill), per-bill
upserts with SHACL validation, the atomic export, and the app's reload on a new graph version.

Uses three real bill records from data/bills (local; skipped when absent) in a temporary store.
"""

from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path

import pytest

from navigator.slice import context, loader
from navigator.slice.ontology import NAV, iri

ROOT = Path(__file__).resolve().parents[1]
BILLS = sorted((ROOT / "data" / "bills").glob("*.json")) if (ROOT / "data" / "bills").exists() else []
needs_bills = pytest.mark.skipif(len(BILLS) < 3 or not (ROOT / "ontology" / "aaa_codes.ttl").exists(),
                                 reason="local bill records or codes not available")


@pytest.fixture(scope="module")
def recs():
    by_id = {r["id"]: r for r in loader.load_bills(context.PATHS["bills"])}
    return [by_id[i] for i in ("us-fed/119/hr/9715", "us-fed/119/hr/6266", "us-fed/119/s/3193")]


@pytest.fixture()
def gs(tmp_path, recs):
    from navigator.pipeline.graph import GraphStore
    g = GraphStore({"store": tmp_path / "g.oxigraph", "graph": tmp_path / "graph.ttl",
                    "public_graph": tmp_path / "graph.public.ttl.gz", "version": tmp_path / "graph.version"})
    g.load_static()
    for r in recs:
        assert g.upsert_bill(r).ok
    return g


@needs_bills
def test_replacing_one_bill_leaves_every_other_bill_unchanged(gs, recs):
    before = gs.triple_counts()
    assert set(before) == {r["id"] for r in recs}
    new = copy.deepcopy(recs[0])
    new["latest_action"] = {"date": "2026-10-30", "text": "Reported by the Committee on the Judiciary."}
    new["sections"][0]["labels"] = []  # e.g. a label withdrawn after review
    r = gs.upsert_bill(new)
    assert r.ok
    after = gs.triple_counts()
    assert after[new["id"]] != before[new["id"]]
    assert {k: v for k, v in after.items() if k != new["id"]} == {k: v for k, v in before.items() if k != new["id"]}
    union = gs.union()
    assert str(union.value(iri(new["id"]), NAV.latestAction)) == "Reported by the Committee on the Judiciary."


@needs_bills
def test_a_bill_that_fails_validation_is_not_written(gs, recs, monkeypatch):
    before = gs.triple_counts()
    built = gs.build

    def without_section_labels(rec):  # a builder bug: provisions lose their section label
        g = built(rec)
        g.remove((None, NAV.sectionLabel, None))
        return g

    monkeypatch.setattr(gs, "build", without_section_labels)
    r = gs.upsert_bill(recs[0])
    assert not r.ok and r.reason.startswith("SHACL")
    monkeypatch.setattr(gs, "build", built)
    assert gs.triple_counts() == before  # the old graph for that bill is still there, untouched
    broken = copy.deepcopy(recs[1])
    broken["sections"][0]["id"] = "us-fed/119/hr/1/sec-2"  # not under this bill
    r2 = gs.upsert_bill(broken)
    assert not r2.ok and r2.reason.startswith("build failed") and gs.triple_counts() == before


@needs_bills
def test_version_history_and_change_flags_reach_the_graph(gs, recs):
    rec = copy.deepcopy(recs[0])
    vid = rec["version_id"]
    rec["versions"] = [{"version": "ih", "version_id": vid, "date": "2026-07-15", "source_url": "u", "content_hash": "h1"},
                       {"version": "rh", "version_id": vid.replace("/v/ih", "/v/rh"), "date": "2026-10-29",
                        "source_url": "u2", "content_hash": None}]
    rec["sections"][0]["change"], rec["sections"][0]["previous_sha256"] = "changed", "abc"
    assert gs.upsert_bill(rec).ok
    g = gs.union()
    versions = set(g.objects(iri(rec["id"]), NAV.hasVersion))
    assert {str(v).rsplit("/", 1)[1] for v in versions} == {"ih", "rh"}
    sec = iri(rec["sections"][0]["id"])
    assert str(g.value(sec, NAV.sectionChange)) == "changed" and str(g.value(sec, NAV.previousTextHash)) == "abc"


@needs_bills
def test_export_is_atomic_codes_only_and_bumps_the_version(gs, recs):
    out1 = gs.export()
    out2 = gs.export()
    assert (out1["version"], out2["version"]) == (1, 2) and out2["bills"] == 3
    paths = gs.paths
    assert json.loads(paths["version"].read_text())["version"] == 2
    assert not list(paths["graph"].parent.glob("*.tmp"))
    from rdflib import Graph
    pub = Graph().parse(data=gzip.decompress(paths["public_graph"].read_bytes()).decode("utf-8"), format="turtle")
    assert len(pub) == out2["public_triples"] and {str(o) for o in pub.objects(None, NAV.nodeId)} >= {r["id"] for r in recs}


def test_app_reloads_when_the_graph_version_changes(tmp_path, monkeypatch):
    from app import main
    loads = []

    class Fake:
        def __init__(self, n):
            self.n, self.bills = n, []

    def fake_load():
        loads.append(1)
        return Fake(len(loads))

    now = [1000.0]
    vf = tmp_path / "graph.version"
    vf.write_text(json.dumps({"version": 1}))
    monkeypatch.setattr(main, "VERSION_FILE", vf)
    monkeypatch.setattr(main, "_clock", lambda: now[0])
    monkeypatch.setattr(main.service, "load", fake_load)
    monkeypatch.setattr(main, "_state", None)
    monkeypatch.setattr(main, "_reload", {"checked": 0.0, "version": None, "thread": None})
    monkeypatch.setenv("GRAPH_RELOAD", "on")
    assert main.state().n == 1
    vf.write_text(json.dumps({"version": 2}))
    now[0] += 30
    assert main.state().n == 1  # checked at most once a minute
    now[0] += 31
    main.state()
    main._reload["thread"].join(5)
    assert main.state().n == 2 and main._reload["version"] == 2
    now[0] += 120
    assert main.state().n == 2 and len(loads) == 2  # same version: no reload
    monkeypatch.setenv("GRAPH_RELOAD", "off")
    vf.write_text(json.dumps({"version": 3}))
    now[0] += 120
    assert main.state().n == 2 and len(loads) == 2  # off: never reloads
