"""Pipeline step 6: the run command (collect -> screen -> classify -> graph -> export -> summary),
the lock, dry runs and the run summary. Recorded fixtures and fakes: no live calls, no model.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from navigator.pipeline import run as R
from navigator.pipeline.sources.base import Source
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore
from tests.test_pipeline_federal import META as FED_META
from tests.test_pipeline_federal import source as replay_federal
from tests.test_pipeline_queue import AI_1, AI_2, CacheOnly, FakeClassifier, record


class FakeGraph:
    def __init__(self, fail: bool = False):
        self.bills, self.fail, self.exports = {}, fail, 0

    def bill_ids(self):
        return sorted(self.bills)

    def upsert_bill(self, rec):
        from navigator.pipeline.graph import Upsert
        if self.fail:
            return Upsert(rec["id"], False, reason="SHACL: test")
        self.bills[rec["id"]] = rec
        return Upsert(rec["id"], True, len(rec["sections"]))

    def remove_bill(self, bid):
        self.bills.pop(bid, None)

    def export(self):
        self.exports += 1
        return {"version": self.exports, "bills": len(self.bills), "triples": 0, "public_triples": 0}

    def bump_version(self):
        self.exports += 1


class OneBill(Source):
    name = "federal"

    def __init__(self, rec, token="t1"):
        self.rec, self.token = rec, token

    def changes(self, since):
        return [{"bill_key": self.rec["id"], "change_token": self.token, "version_hint": None}]

    def fetch(self, key):
        return self.rec


class NoTasks:
    calls = 0

    def extract(self, *a, **k):
        return {"provision": "", "actors": [], "concepts": []}


class NoTorf:
    enabled, updated = False, 0

    def update(self, r, deadline=None):
        return 0

    def save(self):
        pass


@pytest.fixture()
def env(tmp_path):
    return {"state_path": tmp_path / "state.db", "store": RecordStore(tmp_path / "records"), "logs": tmp_path / "logs",
            "matcher": object(), "semantic": False, "tasks": NoTasks(), "cached_tasks": None, "torf_updater": NoTorf()}


def test_two_federal_runs_the_second_reports_zero_changes(env):
    kw = dict(env, graph=FakeGraph(), classifier=FakeClassifier(), cached_classifier=CacheOnly(),
              make=lambda name, session: replay_federal()[0])
    first = R.run(since=FED_META["since"], **kw)
    assert (first["changes_seen"], first["fetched"], first["changed"]) == (3, 3, 3)
    assert first["sources"]["federal"]["bills_with_ai_sections"] == 0 and first["bills_updated"] == 0
    assert first["sources"]["federal"]["cursor_advanced"]
    second = R.run(since=FED_META["since"], **kw)
    assert (second["changes_seen"], second["skipped"], second["fetched"], second["changed"]) == (3, 3, 0, 0)
    with State(env["state_path"]) as st:
        rows = st.db.execute("SELECT summary FROM runs ORDER BY id").fetchall()
    assert [json.loads(r[0])["changed"] for r in rows] == [3, 0]
    assert len(list(env["logs"].glob("run-*.json"))) == 2


def test_an_ai_bill_is_classified_upserted_exported_and_then_skipped(env):
    graph, clf = FakeGraph(), FakeClassifier()
    rec = record([AI_1, AI_2])
    kw = dict(env, graph=graph, classifier=clf, cached_classifier=CacheOnly(), make=lambda n, s: OneBill(rec))
    s = R.run(**kw)
    assert s["sections_queued"] == 2 and s["model_calls"] == 4 and s["bills_updated"] == 1
    assert s["exported"]["version"] == 1 and graph.bills[rec["id"]]["sections"][0]["classified"]
    again = R.run(**kw)
    assert (again["skipped"], again["model_calls"], again["bills_updated"], again["exported"]) == (1, 0, 0, None)


def test_left_over_sections_are_classified_and_their_bill_updated_next_run(env):
    graph = FakeGraph()
    rec = record([AI_1, AI_2])
    kw = dict(env, graph=graph, cached_classifier=CacheOnly(), make=lambda n, s: OneBill(rec))
    clock = _Clock()
    import navigator.pipeline.worker as W
    real_drain = W.drain
    W.drain = lambda *a, **k: real_drain(*a, **{**k, "clock": clock})
    try:
        first = R.run(classifier=FakeClassifier(clock=clock, minutes_per_call=10), max_llm_minutes=5, **kw)
    finally:
        W.drain = real_drain
    assert first["worker"]["pending_left"] == 1
    second = R.run(classifier=FakeClassifier(), **kw)  # nothing new to fetch; the queue finishes
    assert second["skipped"] == 1 and second["worker"]["done"] == 1 and second["bills_updated"] == 1
    assert all(x["classified"] for x in graph.bills[rec["id"]]["sections"])


class _Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_a_bill_the_graph_rejects_is_fetched_again_next_run(env):
    rec = record([AI_1])
    kw = dict(env, classifier=FakeClassifier(), cached_classifier=CacheOnly(), make=lambda n, s: OneBill(rec))
    s = R.run(graph=FakeGraph(fail=True), **kw)
    assert s["graph_failures"] and not s["sources"]["federal"]["cursor_advanced"]
    with State(env["state_path"]) as st:
        assert st.bill(rec["id"]) is None and st.cursor("federal") is None
    assert R.run(graph=FakeGraph(), **kw)["fetched"] == 1


def test_dry_run_writes_nothing(env):
    rec = record([AI_1, AI_2])
    s = R.run(dry_run=True, graph=FakeGraph(), classifier=FakeClassifier(), make=lambda n, s: OneBill(rec), **env)
    assert s["would_queue"] == 2 and s["model_calls"] == 0
    assert not env["state_path"].exists() and not env["store"].all() and not env["logs"].exists()


def test_an_unknown_source_is_refused(env):
    with pytest.raises(R.UnknownSource, match="unknown source"):
        R.run(sources=("texas-direct",), **env)


def test_the_lock_stops_an_overlapping_run(tmp_path):
    lock = tmp_path / "run.lock"
    with R.RunLock(lock):
        assert json.loads(lock.read_text())["pid"] == os.getpid()
        with pytest.raises(R.Locked, match=f"process {os.getpid()}"):
            with R.RunLock(lock):
                pass
    assert not lock.exists()


def test_a_crashed_runs_lock_is_taken_over_at_once(tmp_path):
    import subprocess
    import sys
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    dead = int(done.stdout)  # that process has exited
    assert R.process_alive(dead) is False and R.process_alive(os.getpid()) is True
    lock = tmp_path / "run.lock"
    lock.write_text(json.dumps({"pid": dead, "started": "2026-11-01T02:00:00Z"}))
    with R.RunLock(lock) as held:  # fresh, but its process is gone: no 12-hour wait
        assert held.took_over


def test_a_live_lock_is_never_taken_over_and_age_decides_only_when_unknown(tmp_path):
    lock = tmp_path / "run.lock"
    old = time.time() - 13 * 3600
    lock.write_text(json.dumps({"pid": os.getpid()}))  # alive (this test process), and old
    os.utime(lock, (old, old))
    with pytest.raises(R.Locked):
        with R.RunLock(lock):
            pass
    lock.write_text("not json")  # no process ID: age decides
    with pytest.raises(R.Locked):
        with R.RunLock(lock):
            pass
    os.utime(lock, (old, old))
    with R.RunLock(lock) as held:
        assert held.took_over


def test_main_prints_a_summary_and_refuses_while_locked(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(R, "LOCK", tmp_path / "run.lock")
    (tmp_path / "run.lock").write_text("{}")
    monkeypatch.setattr(R.RunLock.__init__, "__defaults__", (tmp_path / "run.lock", R.LOCK_STALE_HOURS))
    assert R.main(["run", "--dry-run"]) == 2 and "Not started" in capsys.readouterr().out


def test_until_done_runs_checkpoint_rounds_until_the_queue_is_empty(env):
    import navigator.pipeline.worker as W
    graph, clock = FakeGraph(), _Clock()
    texts = [AI_1, AI_2, AI_1.replace("each consumer", "each applicant"), AI_2.replace("developer", "deployer")]
    rec = record(texts)
    real_drain = W.drain
    W.drain = lambda *a, **k: real_drain(*a, **{**k, "clock": clock})
    try:
        s = R.run(graph=graph, classifier=FakeClassifier(clock=clock, minutes_per_call=10), cached_classifier=CacheOnly(),
                  make=lambda n, sess: OneBill(rec), until_done=True, checkpoint_minutes=15, concurrency=1, **env)
    finally:
        W.drain = real_drain
    # Each section takes 10 "minutes": a 15-minute checkpoint fits two, so two rounds, each exported.
    assert s["rounds"] == 2 and s["worker"]["done"] == 4 and s["worker"]["pending_left"] == 0
    assert graph.exports == 2 and all(x["classified"] for x in graph.bills[rec["id"]]["sections"])


class CrashingGraph(FakeGraph):
    """Stops the run where a crash or a stopped job would: after classification, before the graph."""

    def upsert_bill(self, rec):
        raise RuntimeError("stopped")


class MustNotFetch(OneBill):
    def fetch(self, key):
        raise AssertionError(f"{key} was fetched again")


def test_a_restart_resumes_saved_records_instead_of_fetching_them_again(env):
    rec = record([AI_1, AI_2])
    kw = dict(env, classifier=FakeClassifier(), cached_classifier=CacheOnly())
    with pytest.raises(RuntimeError):
        R.run(graph=CrashingGraph(), make=lambda n, s: OneBill(rec), **kw)
    with State(env["state_path"]) as st:
        assert st.bill(rec["id"]) is None  # not marked seen: the graph never had it
    graph = FakeGraph()
    s = R.run(graph=graph, make=lambda n, s: MustNotFetch(rec), **kw)
    assert (s["fetched"], s["resumed"], s["bills_updated"], s["model_calls"]) == (0, 1, 1, 0)
    assert all(x["classified"] for x in graph.bills[rec["id"]]["sections"])
    assert s["sources"]["federal"]["cursor_advanced"]
    assert R.run(graph=graph, make=lambda n, s: MustNotFetch(rec), **kw)["skipped"] == 1


def test_a_new_change_token_is_fetched_not_resumed(env):
    rec = record([AI_1])
    kw = dict(env, classifier=FakeClassifier(), cached_classifier=CacheOnly())
    with pytest.raises(RuntimeError):
        R.run(graph=CrashingGraph(), make=lambda n, s: OneBill(rec, token="t1"), **kw)
    s = R.run(graph=FakeGraph(), make=lambda n, s: OneBill(rec, token="t2"), **kw)
    assert (s["fetched"], s["resumed"]) == (1, 0)


def test_records_saved_before_the_pipeline_noted_tokens_resume_on_the_legiscan_change_hash():
    from navigator.pipeline import ingest
    from navigator.pipeline.sources.legiscan import LegiScanStates
    old = {"id": "us-ak/2025-2026/hb/251", "source": {"change_hash": "abc"}, "pipeline": {}}
    assert ingest.saved_token(LegiScanStates, old) == "abc"
    assert ingest.saved_token(LegiScanStates, {**old, "pipeline": {"change_token": None}}) is None  # graph-rejected
    assert ingest.saved_token(Source, old) is None  # a source with no token in its records always fetches



def test_the_torf_limit_counts_torf_time_not_time_since_the_run_started():
    now = [0.0]
    t = R.TorfTime(30, clock=lambda: now[0])
    now[0] = 7200.0  # two hours of classification first
    deadline = t.start()
    assert deadline == 7200.0 + 1800 and not t.spent  # the full 30 minutes are still there
    now[0] += 600
    t.stop()
    assert t.left == 1200 and t.start() == now[0] + 1200
    now[0] += 1200
    t.stop()
    assert t.spent and t.start() == now[0]  # used up: the next step stops at once
    assert R.TorfTime(None).start() is None and not R.TorfTime(None).spent
