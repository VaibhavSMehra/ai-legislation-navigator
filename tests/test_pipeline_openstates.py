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
from navigator.pipeline.store import RecordStore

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
    store = RecordStore(tmp_path / "records")
    store.save({"id": "us-co/2026-2026/sb/189", "sections": [{"id": "x"}]})
    src = O.OpenStatesBulk(FakeClient(st), ["CO", "AR"], root=tmp_path / "bulk", sessions_path=tmp_path / "sessions.json",
                           terms=["artificial intelligence", "automated decision system"], store=store)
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


# Nightly update-states ---------------------------------------------------------------------------

from datetime import date  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from navigator.pipeline.sources.legiscan import BudgetExceeded  # noqa: E402

TODAY = date(2026, 11, 5)
KEY = "us-co/2026-2026/hb/1049"
SESSIONS = {"CO": [{"identifier": "2026A", "classification": "primary", "start_date": "2026-01-14", "end_date": "2026-05-13"}],
            "OR": [{"identifier": "2026R1", "classification": "", "start_date": "2026-02-02", "end_date": "2026-03-09"}]}


def _api(ident, when="2026-05-29", text="Governor Signed", title="Concerning roads", versions=()):
    return {"id": f"ocd-bill/{ident}", "identifier": ident, "title": title, "latest_action_date": when,
            "latest_action_description": text, "versions": list(versions)}


class FakeApi:
    """Pages per state; `budget` raises like the real client once it is spent."""

    def __init__(self, state, pages, budget=None):
        self.state, self.pages, self.budget, self.requests_this_run, self.calls = state, pages, budget, 0, []

    def updated_bills(self, st, session, since, page):
        if self.budget is not None and self.requests_this_run >= self.budget:
            raise BudgetExceeded("spent")
        self.requests_this_run += 1
        self.calls.append((st, session, since, page))
        pages = self.pages.get(st, [[]])
        return {"results": pages[page - 1], "pagination": {"max_page": len(pages)}}


class FakeGraph:
    def __init__(self, ok=True):
        self.ok, self.upserts, self.exports = ok, [], 0

    def upsert_bill(self, rec):
        self.upserts.append(rec["id"])
        return SimpleNamespace(ok=self.ok, reason="" if self.ok else "shape")

    def export(self):
        self.exports += 1
        return {"version": 1, "bills": 1}


@pytest.fixture
def night(tmp_path):
    st = State(tmp_path / "state.db")
    store = RecordStore(tmp_path / "records")
    store.save({"id": KEY, "title": "Concerning roads", "sections": [{"id": KEY + "/sec-1"}],
                "latest_action": {"date": "2026-03-01", "text": "Introduced"},
                "versions": [{"date": "2026-01-14"}], "source": {"name": "legiscan", "change_hash": "lshash"}})
    st.record_bill(KEY, "legiscan", "lshash", "sha256:x")
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps(SESSIONS), encoding="utf-8")
    yield st, store, path
    st.close()


def _run(api, store, graph, path, states=("CO",), **kw):
    return O.update_states(api, store, graph, list(states), terms=["artificial intelligence"], today=TODAY,
                           sessions_path=path, **kw)


def test_a_newer_action_updates_the_record_and_leaves_legiscan_tracking_alone(night):
    st, store, path = night
    g = FakeGraph()
    s = _run(FakeApi(st, {"CO": [[_api("HB 1049")]]}), store, g, path)
    rec = store.load(KEY)
    assert rec["latest_action"] == {"date": "2026-05-29", "text": "Governor Signed"}
    assert rec["source"]["name"] == "legiscan" and rec["source"]["status_update"]["name"] == "openstates"
    assert g.upserts == [KEY] and g.exports == 1 and s["status_updated"] == 1
    assert st.bill(KEY)["change_token"] == "lshash" and st.bill(KEY)["source"] == "legiscan"  # step 3 compares this
    assert st.queue_counts() == {}  # nothing to classify: the text didn't change
    assert st.cursor("openstates:CO")


def test_the_same_date_in_other_words_is_not_a_change(night):
    st, store, path = night
    g = FakeGraph()
    s = _run(FakeApi(st, {"CO": [[_api("HB 1049", "2026-03-01", "First reading")]]}), store, g, path)
    assert s["unchanged"] == 1 and not g.upserts and not g.exports
    assert store.load(KEY)["latest_action"]["text"] == "Introduced"


def test_what_needs_text_is_noted_and_the_rest_is_not(night):
    st, store, path = night
    new_version = _api("HB 1049", "2026-03-01", versions=[{"date": "2026-04-02"}])
    ai_bill = _api("SB 7", title="Concerning artificial intelligence in schools")
    other = _api("SB 8", title="Concerning roads")
    s = _run(FakeApi(st, {"CO": [[new_version, ai_bill, other]]}), store, FakeGraph(), path)
    assert st.needs_text() == {"new bill": 1, "new version": 1}
    assert s["needs_text"] == 2 and s["untracked"] == 1


def test_pages_are_followed_and_the_next_night_starts_from_the_cursor(night):
    st, store, path = night
    api = FakeApi(st, {"CO": [[_api("HB 1")], [_api("HB 2")]]})
    _run(api, store, FakeGraph(), path)
    assert [c[3] for c in api.calls] == [1, 2] and api.calls[0][2] == "2026-10-29T00:00:00"  # first run: 7 days back
    cursor = st.cursor("openstates:CO")
    later = FakeApi(st, {})
    _run(later, store, FakeGraph(), path)
    assert later.calls[0][2] == cursor


def test_the_budget_stops_the_run_and_the_waiting_state_goes_first_next_night(night):
    st, store, path = night
    api = FakeApi(st, {"CO": [[]], "OR": [[]]}, budget=1)
    s = _run(api, store, FakeGraph(), path, states=("CO", "OR"))
    assert s["budget_reached"] and s["requests"] == 1
    assert st.cursor("openstates:CO") and st.cursor("openstates:OR") is None
    nxt = FakeApi(st, {"CO": [[]], "OR": [[]]}, budget=1)
    _run(nxt, store, FakeGraph(), path, states=("CO", "OR"))
    assert nxt.calls[0][0] == "OR"


def test_a_real_client_stops_at_its_budget(night):
    st, _, _ = night

    class Http:
        def get(self, *a, **k):
            return SimpleNamespace(json=lambda: {})

    c = O.OpenStatesClient("k", st, Http(), budget=2)
    c.get("/a")
    c.get("/a")
    with pytest.raises(BudgetExceeded):
        c.get("/a")
    assert st.queries("openstates") == 2  # the refused request was never sent or counted


def test_a_bill_the_graph_refuses_is_seen_again(night):
    st, store, path = night
    s = _run(FakeApi(st, {"CO": [[_api("HB 1049")]]}), store, FakeGraph(ok=False), path)
    assert s["graph_failures"] and st.cursor("openstates:CO") is None
    assert store.load(KEY)["latest_action"]["text"] == "Introduced"  # not saved, so it is a change again


def test_dry_run_writes_nothing(night):
    st, store, path = night
    s = _run(FakeApi(st, {"CO": [[_api("HB 1049"), _api("SB 7", title="artificial intelligence")]]}), store, None, path,
             dry_run=True)
    assert s["status_updated"] == 1 and s["needs_text"] == 1
    assert store.load(KEY)["latest_action"]["text"] == "Introduced"
    assert st.needs_text() == {} and st.cursor("openstates:CO") is None


def test_current_session_is_the_newest_regular_one_started():
    sessions = [{"identifier": "2025", "classification": "", "start_date": "2025-01-06"},
                {"identifier": "2026S", "classification": "special", "start_date": "2026-06-01"},
                {"identifier": "2027", "classification": "", "start_date": "2027-01-04"}]
    assert O.current_session(sessions, TODAY)["identifier"] == "2025"
    assert O.current_session([], TODAY) is None


def test_a_session_keeps_the_label_legiscan_gave_it(tmp_path):
    with State(tmp_path / "state.db") as st:
        ca = [{"identifier": "20252026", "start_date": "2024-12-02", "end_date": "2026-11-30"}]
        assert O.session_label(st, "CA", ca, "20252026") == "2024-2026"  # nothing known: the API's years
        st.record_bill("us-ca/2025-2026/sb/53", "legiscan", "h", "x")
        st.record_bill("us-ca/2025-2026-special-99/sb/1", "legiscan", "h", "x")
        assert O.session_label(st, "CA", ca, "20252026") == "2025-2026"  # the same bill, the same key
        old = [{"identifier": "2023", "start_date": "2023-01-01", "end_date": "2023-12-31"}]
        assert O.session_label(st, "CA", old, "2023") == "2023-2023"  # no overlap: not forced onto another session


def test_a_busy_state_keeps_its_place_when_the_budget_runs_out(night):
    st, store, path = night
    pages = [[{**_api("HB 1"), "updated_at": "2026-11-01T10:00:00+00:00"}],
             [{**_api("HB 2"), "updated_at": "2026-11-02T10:00:00+00:00"}], [_api("HB 3")]]
    s = _run(FakeApi(st, {"CO": pages}, budget=2), store, FakeGraph(), path)
    assert s["budget_reached"] and not s["states"]["CO"]["done"]
    assert st.cursor("openstates:CO") == "2026-11-02T10:00:00+00:00"  # next night starts here, not at page 1
    nxt = FakeApi(st, {"CO": [[]]})
    _run(nxt, store, FakeGraph(), path)
    assert nxt.calls[0][2] == "2026-11-02T10:00:00+00:00"


def test_the_api_daily_limit_stops_the_run_cleanly(night):
    st, _, _ = night
    from navigator.sources.http import HttpError

    class Http:
        def get(self, *a, **k):
            raise HttpError("GET https://v3.openstates.org/bills failed: HTTP 429")

    with pytest.raises(O.RateLimited):
        O.OpenStatesClient("k", st, Http()).get("/bills")
    assert issubclass(O.RateLimited, BudgetExceeded)  # handled where the budget is

    class Down:
        def get(self, *a, **k):
            raise HttpError("GET https://v3.openstates.org/bills failed: HTTP 500")

    with pytest.raises(HttpError):  # any other failure is still an error
        O.OpenStatesClient("k", st, Down()).get("/bills")


def test_a_special_session_is_known_by_its_name_too():
    ga = [{"identifier": "2025_26", "name": "2025-2026 Regular Session", "classification": "", "start_date": "2025-01-13"},
          {"identifier": "2026_ss", "name": "2026 Special Session", "classification": "", "start_date": "2026-06-17"}]
    assert O.current_session(ga, TODAY)["identifier"] == "2025_26"


def test_a_legiscan_record_with_no_sections_is_replaced_not_matched(setup):
    st, src, _ = setup
    src.store.save({"id": "us-co/2026-2026/sb/189", "sections": []})  # an AI bill whose text came through as one block
    changes = src.changes(None)
    assert "us-co/2026-2026/sb/189" in [c["bill_key"] for c in changes]
    assert src.stats["CO"]["replaced_legiscan"] == 1 and src.stats["CO"]["matched_legiscan"] == 0
    rec = src.fetch("us-co/2026-2026/sb/189")
    assert rec["id"] == "us-co/2026-2026/sb/189" and rec["source"]["name"] == "openstates"  # same key: no duplicate
