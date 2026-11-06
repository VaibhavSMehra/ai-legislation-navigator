"""Open States backfill (navigator/pipeline/sources/openstates.py): bulk files are screened with
LegiScan's search terms, keyed like LegiScan bills, matched to bills LegiScan already gave us, and
skipped on re-runs. A made-up bulk file and a fake API; nothing is downloaded."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from navigator.pipeline import ingest
from navigator.pipeline.sources import openstates as O
from navigator.pipeline.sources.base import validate_record
from navigator.pipeline.state import State

AI_TEXT = ("State of Colorado\nA BILL FOR AN ACT CONCERNING ARTIFICIAL INTELLIGENCE.\n"
           "SECTION 1. Definitions. \"Artificial intelligence system\" means a machine-based system.\n"
           "SECTION 2. A deployer of an automated decision system shall disclose its use.\n")


def _bill(ident: str, text: str, title: str = "Concerning things", last: str = "Introduced") -> dict:
    return {"id": f"ocd-bill/{ident.replace(' ', '')}", "legislative_session": "2026A", "identifier": ident,
            "title": title, "chamber": "lower", "classification": ["bill"], "abstracts": [],
            "actions": [{"description": "Introduced In House", "date": "2026-01-14T00:00:00+00:00", "order": 1},
                        {"description": last, "date": "2026-03-02T00:00:00+00:00", "order": 2}],
            "sponsors": [{"name": "Rep. B", "primary": False}, {"name": "Rep. A", "primary": True}],
            "versions": [{"note": "Introduced", "date": "2026-01-14", "links": [{"url": "https://leg.example/hb.pdf",
                                                                              "media_type": "application/pdf"}]}],
            "sources": [{"url": "https://leg.example/hb"}], "raw_text": text, "raw_text_url": "https://leg.example/hb.pdf"}


class FakeClient:
    def __init__(self, state):
        self.state, self.requests_this_run = state, 0

    def sessions(self, st):
        self.requests_this_run += 1
        self.state.count_queries("openstates")
        return [{"identifier": "2026A", "start_date": "2026-01-14", "end_date": "2026-05-06"}]


@pytest.fixture
def setup(tmp_path):
    folder = tmp_path / "bulk" / "CO_2026A_json_x" / "CO" / "2026A"
    folder.mkdir(parents=True)
    (folder.parents[1] / "README").write_text("State: CO\nGenerated At: 2026-11-05 06:00:00.0\n", encoding="utf-8")
    bills = [_bill("HB 1001", AI_TEXT), _bill("HB 1002", "SECTION 1. Roads and bridges.\n"),
             _bill("HB 1003", ""), _bill("SB 189", AI_TEXT), _bill("LC 1224", AI_TEXT)]
    (folder / "CO_2026A_bills.json").write_text(json.dumps(bills), encoding="utf-8")
    st = State(tmp_path / "state.db")
    st.record_bill("us-co/2026-2026/sb/189", "legiscan", "lshash", "sha256:x")  # LegiScan already has SB 189
    src = O.OpenStatesBulk(FakeClient(st), ["CO", "AR"], root=tmp_path / "bulk", sessions_path=tmp_path / "sessions.json",
                           terms=["artificial intelligence", "automated decision system"])
    yield st, src, tmp_path
    st.close()


def test_screen_key_and_match(setup):
    st, src, _ = setup
    changes = src.changes(None)
    assert [c["bill_key"] for c in changes] == ["us-co/2026-2026/hb/1001"]
    s = src.stats["CO"]
    assert (s["bills"], s["drafts"], s["no_text"], s["screened_out"], s["candidates"], s["matched_legiscan"]) == \
        (5, 1, 1, 1, 2, 1)  # the draft request (LC) is skipped even though it mentions AI
    assert st.key_for("openstates", "ocd-bill/SB189") == "us-co/2026-2026/sb/189"  # matched, not duplicated
    assert src.stats["AR"] == {"file": None}  # no bulk file downloaded for it


def test_record_has_the_pipeline_shape_and_its_source(setup):
    st, src, _ = setup
    src.changes(None)
    rec = src.fetch("us-co/2026-2026/hb/1001")
    assert validate_record(rec) == []
    assert [x["label"] for x in rec["sections"]] == ["Preamble", "Sec. 1", "Sec. 2"]
    assert rec["source"]["name"] == "openstates" and "Open States" in rec["source"]["credit"]
    assert rec["sponsors"][0] == "Rep. A" and rec["chamber"] == "House"
    assert rec["latest_action"] == {"date": "2026-03-02", "text": "Introduced"}
    assert st.key_for("openstates", "ocd-bill/HB1001") == "us-co/2026-2026/hb/1001"


def test_session_years_come_from_the_api_once(setup):
    st, src, tmp = setup
    src.changes(None)
    src.changes(None)
    assert st.queries("openstates") == 1  # cached after the first request
    assert json.loads((tmp / "sessions.json").read_text())["CO"][0]["identifier"] == "2026A"


def test_rerun_skips_unchanged_bills_and_refetches_changed_ones(setup):
    st, src, tmp = setup
    c = ingest.collect(src, st)
    assert len(c.changed) == 1
    for f in c.changed:
        ingest.mark_seen(st, "openstates", f)
    again = ingest.collect(src, st)
    assert again.skipped == 1 and not again.changed  # idempotent
    f = next(tmp.glob("bulk/*/*/*/*_bills.json"))
    bills = json.loads(f.read_text())
    bills[0]["actions"][-1]["description"] = "Passed House"
    f.write_text(json.dumps(bills), encoding="utf-8")
    later = ingest.collect(src, st)
    assert len(later.changed) == 1  # a new latest action is a change


def test_the_key_never_goes_in_a_url():
    calls = []

    class Http:
        def get(self, url, **kw):
            calls.append((url, kw))

            class R:
                def json(self):
                    return {"legislative_sessions": []}
            return R()

    class St:
        def count_queries(self, *a):
            pass

    c = O.OpenStatesClient("secret-key", St(), Http())
    c.sessions("co")
    url, kw = calls[0]
    assert "secret-key" not in url and "secret-key" not in json.dumps(kw.get("params", {}))
    assert kw["headers"] == {"X-API-KEY": "secret-key"} and "secret" not in repr(c)


def test_backfill_caps_bills_and_torf_time(monkeypatch):
    from navigator.pipeline import run as R
    got = {}

    def fake_run(**kw):
        got.update(kw)
        return {"dry_run": True, "changes_seen": 0, "skipped": 0, "fetched": 0, "changed": 0, "sections_queued": 0,
                "from_cache": 0, "model_calls": 0, "bills_updated": 0, "bills_removed": 0, "failures": [],
                "graph_failures": [], "api_queries": {}, "seconds": 0, "sources": {}}
    monkeypatch.setattr(R, "run", fake_run)
    monkeypatch.setattr(R, "RunLock", __import__("contextlib").nullcontext)
    R.main(["backfill", "--states", "ar,mt", "--dry-run"])
    assert got["sources"] == ("openstates",) and got["states"] == ["AR", "MT"]
    assert got["limit"] == R.BACKFILL_LIMIT == 25 and got["max_torf_minutes"] == R.BACKFILL_TORF_MINUTES
