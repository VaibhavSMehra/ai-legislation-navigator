"""Pipeline step 1: state.db round-trips and the Source interface."""

from __future__ import annotations

import glob
import json
from pathlib import Path

import pytest

from navigator.pipeline.sources.base import Source, sha256, validate_record
from navigator.pipeline.state import State, month_of

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def st(tmp_path):
    with State(tmp_path / "state.db") as s:
        yield s


def test_schema_has_the_five_tables(st):
    names = {r[0] for r in st.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"cursors", "bills", "queue", "runs", "api_usage"} <= names


def test_cursor_round_trip(st):
    assert st.cursor("federal") is None
    st.set_cursor("federal", "2026-10-29T02:00:00Z")
    st.set_cursor("federal", "2026-10-30T02:00:00Z")
    assert st.cursor("federal") == "2026-10-30T02:00:00Z"


def test_bill_skip_rule_needs_token_and_hash_to_match(st):
    st.record_bill("us-fed/119/hr/1", "federal", "t1", "h1", seen="2026-10-30T02:00:00Z")
    assert st.bill("us-fed/119/hr/1")["last_seen_utc"] == "2026-10-30T02:00:00Z"
    assert st.unchanged("us-fed/119/hr/1", "t1", "h1") and st.unchanged("us-fed/119/hr/1", "t1")
    assert not st.unchanged("us-fed/119/hr/1", "t2", "h1")
    assert not st.unchanged("us-fed/119/hr/1", "t1", "h2")
    assert not st.unchanged("us-fed/119/hr/2", "t1", "h1")
    st.record_bill("us-fed/119/hr/1", "federal", "t2", "h2")
    assert st.unchanged("us-fed/119/hr/1", "t2", "h2")


def test_queue_same_text_is_a_no_op_new_text_requeues(st):
    assert st.enqueue("u1", "b", "sha-a") is True
    assert st.enqueue("u1", "b", "sha-a") is False
    st.attempt("u1")
    st.mark("u1", "done")
    assert st.enqueue("u1", "b", "sha-a") is False and st.queue_counts() == {"done": 1}
    assert st.enqueue("u1", "b", "sha-b") is True  # the text changed: back to pending, attempts reset
    row = st.pending()[0]
    assert (row["unit_id"], row["status"], row["attempts"], row["text_sha256"]) == ("u1", "pending", 0, "sha-b")
    with pytest.raises(ValueError):
        st.mark("u1", "bogus")


def test_pending_skips_units_out_of_attempts(st):
    st.enqueue("u1", "b", "x")
    st.enqueue("u2", "b", "y")
    for _ in range(3):
        st.attempt("u2")
    assert [r["unit_id"] for r in st.pending(max_attempts=3)] == ["u1"]
    assert len(st.pending(limit=0)) == 0


def test_runs_and_api_usage(st):
    rid = st.start_run("2026-10-30T02:00:00Z")
    st.finish_run(rid, {"changes": 3, "fetched": 1}, finished="2026-10-30T02:05:00Z")
    assert st.run(rid) == {"id": rid, "started": "2026-10-30T02:00:00Z", "finished": "2026-10-30T02:05:00Z",
                           "summary": {"changes": 3, "fetched": 1}}
    assert st.count_queries("legiscan", month="2026-10") == 1
    assert st.count_queries("legiscan", 4, month="2026-10") == 5
    assert st.queries("legiscan", "2026-11") == 0 and month_of("2026-10-30T02:00:00Z") == "2026-10"


def test_state_persists_across_connections(tmp_path):
    with State(tmp_path / "s.db") as a:
        a.set_cursor("federal", "2026-10-30T00:00:00Z")
        a.enqueue("u1", "b", "x")
    with State(tmp_path / "s.db") as b:
        assert b.cursor("federal") == "2026-10-30T00:00:00Z" and b.pending()[0]["unit_id"] == "u1"


def _record(text="Sec. 2. The Secretary shall publish guidance.") -> dict:
    return {"id": "us-fed/119/hr/1", "jurisdiction": "US-federal", "session": "119", "chamber": "House",
            "bill_type": "hr", "number": 1, "version": "ih", "version_id": "BILLS-119hr1ih", "bill": "H.R. 1",
            "title": "A test bill", "introduced_date": "2026-01-01", "latest_action": {"date": "2026-01-01", "text": "x"},
            "sponsors": [], "committees": [], "urls": {},
            "source": {"name": "govinfo", "retrieved_at": "2026-10-30T02:00:00Z", "content_hash": sha256(text)},
            "versions": [{"version": "ih", "version_id": "BILLS-119hr1ih", "date": "2026-01-01",
                          "source_url": "https://www.govinfo.gov/app/details/BILLS-119hr1ih", "content_hash": sha256(text)}],
            "sections": [{"id": "us-fed/119/hr/1/sec-2", "label": "Sec. 2", "heading": "Guidance", "section_index": 0,
                          "text": text, "text_sha256": sha256(text)}]}


class FakeSource(Source):
    name = "fake"

    def __init__(self, records):
        self.records = records

    def changes(self, since):
        return [{"bill_key": k, "change_token": "t", "version_hint": "ih"} for k in self.records]

    def fetch(self, bill_key):
        return self.records[bill_key]


def test_source_interface_and_record_shape():
    with pytest.raises(TypeError):
        Source()  # abstract
    src = FakeSource({"us-fed/119/hr/1": _record()})
    ch = src.changes("2026-10-29T00:00:00Z")
    assert ch == [{"bill_key": "us-fed/119/hr/1", "change_token": "t", "version_hint": "ih"}]
    assert validate_record(src.fetch(ch[0]["bill_key"])) == []


def test_validate_record_catches_drift():
    bad = _record()
    del bad["urls"]
    bad["source"].pop("retrieved_at")
    bad["sections"][0]["text"] = "changed"
    assert validate_record(bad) == ["missing urls", "missing source.retrieved_at",
                                    "section 0: text_sha256 doesn't match its text"]


def test_version_history_is_oldest_first_and_ends_with_the_carried_version():
    later = {"version": "rh", "version_id": "BILLS-119hr1rh", "date": "2026-03-01", "source_url": "u",
             "content_hash": None}
    rec = _record()
    rec["versions"].append(later)  # a newer version listed, but the record carries the older one
    assert validate_record(rec) == ["the last version isn't the one the record carries",
                                    "the last version's content_hash doesn't match source.content_hash"]
    rec = _record()
    rec["versions"].insert(0, later)  # newest first
    assert validate_record(rec) == ["versions aren't oldest first"]
    rec["versions"] = []
    assert "no versions" in validate_record(rec)


@pytest.mark.skipif(not glob.glob(str(ROOT / "data" / "bills" / "*.json")), reason="no exported bills")
def test_existing_bill_records_have_the_interface_shape():
    """The interface is the shape data/bills/*.json already uses (plus source.name)."""
    rec = json.loads(Path(sorted(glob.glob(str(ROOT / "data" / "bills" / "*.json")))[0]).read_text(encoding="utf-8"))
    rec["source"] = {**rec["source"], "name": "govinfo"}
    rec["versions"] = [{"version": rec["version"], "version_id": rec["version_id"], "date": rec["introduced_date"],
                        "source_url": rec["urls"]["govinfo_html"], "content_hash": rec["source"]["content_hash"]}]
    assert validate_record(rec) == []
