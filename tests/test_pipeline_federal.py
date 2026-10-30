"""Pipeline step 2: the federal source against recorded responses (no live calls).

Fixtures: tests/fixtures/pipeline/federal.json, recorded by scripts/record_pipeline_fixtures.py
(keys stripped; the listings trimmed to the bills fetched).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from navigator.pipeline import ingest
from navigator.pipeline.replay import ReplaySession
from navigator.pipeline.sources.base import record_hash, validate_record
from navigator.pipeline.sources.federal import FederalSource, parse_key
from navigator.pipeline.state import State
from navigator.sources.congress import CongressClient
from navigator.sources.govinfo import GovInfoClient
from navigator.sources.http import HttpClient

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "pipeline"
META = json.loads((FIX / "federal.meta.json").read_text(encoding="utf-8"))


def source():
    session = ReplaySession.from_file(FIX / "federal.json")
    http = HttpClient(delay=0, max_retries=0, session=session)
    return FederalSource(GovInfoClient("TESTKEY", http), CongressClient("TESTKEY", http), now=lambda: META["now"]), session


def _raw_snapshot():
    raw = ROOT / "data" / "raw"
    if not raw.exists():
        return (0, 0.0)
    n, newest = 0, 0.0
    for dirpath, _, files in os.walk(raw):
        for f in files:
            n += 1
            newest = max(newest, os.stat(os.path.join(dirpath, f)).st_mtime)
    return n, newest


def test_changes_merge_both_listings_into_one_token_per_bill():
    src, _ = source()
    ch = src.changes(META["since"])
    assert [c["bill_key"] for c in ch] == sorted(META["bills"])
    for c in ch:
        assert c["change_token"].count("govinfo:") + c["change_token"].count("congress:") >= 1
        parse_key(c["bill_key"])


def test_fetch_builds_a_valid_record_in_memory():
    src, session = source()
    rec = src.fetch(META["bills"][0])
    assert validate_record(rec) == []
    assert rec["id"] == META["bills"][0] and rec["jurisdiction"] == "US-federal"
    assert rec["versions"][-1]["version_id"] == rec["version_id"] and rec["versions"][-1]["content_hash"].startswith("sha256:")
    assert all(s["id"].startswith(rec["id"] + "/") for s in rec["sections"])
    assert rec["urls"]["congress_gov"].startswith("https://www.congress.gov/bill/119th-congress/")
    assert not any("api_key" in c for c in session.calls)  # keys never reach the fixture keys
    assert record_hash(rec) == record_hash({**rec, "source": {**rec["source"], "retrieved_at": "later"}})


def test_second_run_reports_zero_changes_and_writes_no_raw_files(tmp_path):
    before = _raw_snapshot()
    with State(tmp_path / "state.db") as st:
        src, _ = source()
        first = ingest.collect(src, st, since=META["since"])
        assert len(first.changed) == len(META["bills"]) and not first.failures
        assert all(not f.known for f in first.changed)
        for f in first.changed:  # downstream handled them
            ingest.mark_seen(st, "federal", f)
        assert ingest.finish(st, first) and st.cursor("federal") == first.started

        src2, session2 = source()
        second = ingest.collect(src2, st, since=META["since"])
        s = second.summary()
        assert (s["changes_seen"], s["skipped"], s["fetched"], s["changed"]) == (len(META["bills"]), len(META["bills"]), 0, 0)
        assert all("/collections/" in c or "/v3/bill/119?" in c for c in session2.calls)  # listings only, no fetches
    assert _raw_snapshot() == before


def test_new_token_same_content_is_fetched_but_not_changed(tmp_path):
    with State(tmp_path / "state.db") as st:
        src, _ = source()
        key = META["bills"][0]
        rec = src.fetch(key)
        st.record_bill(key, "federal", "an older token", record_hash(rec))
        c = ingest.collect(source()[0], st, since=META["since"])
        assert c.unchanged_content == 1 and key not in [f.record["id"] for f in c.changed]
        assert st.unchanged(key, next(x["change_token"] for x in source()[0].changes(META["since"]) if x["bill_key"] == key))


def test_limit_defers_the_rest_and_keeps_the_cursor(tmp_path):
    with State(tmp_path / "state.db") as st:
        c = ingest.collect(source()[0], st, since=META["since"], limit=1)
        assert c.fetched == 1 and c.deferred == len(META["bills"]) - 1
        assert not ingest.finish(st, c) and st.cursor("federal") is None


def test_a_failed_fetch_is_reported_and_the_run_goes_on(tmp_path):
    src, session = source()
    first_xml = next(k for k in session.recorded if k.endswith("/xml"))
    del session.recorded[first_xml]
    with State(tmp_path / "state.db") as st:
        c = ingest.collect(src, st, since=META["since"])
        assert len(c.failures) == 1 and c.failures[0]["stage"] == "fetch"
        assert len(c.changed) == len(META["bills"]) - 1 and not ingest.finish(st, c)
