"""Time questions ("what's new this week", "since October 1") and version history on bill cards.

Frozen test graph (96 bills; data retrieved October 10, 2026) with a fixed "today", plus a small
graph built from a pipeline record with two text versions and a changed section.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from rdflib import Graph

from app import presentation as P
from app import router, service
from navigator.pipeline.process import Processor
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore
from navigator.slice import answer as A
from navigator.slice import bills as B
from navigator.slice import kg
from navigator.slice.timeframe import default_window, parse_window
from tests.test_pipeline_queue import AI_1, AI_2, record

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
TODAY = date(2026, 10, 31)  # a Saturday


@pytest.mark.parametrize("q,start,end", [
    ("What's new this week?", "2026-10-26", "2026-10-31"),
    ("Which bills moved last week?", "2026-10-19", "2026-10-25"),
    ("anything last month", "2026-09-01", "2026-09-30"),
    ("What changed since October 1?", "2026-10-01", "2026-10-31"),
    ("since 10/15", "2026-10-15", "2026-10-31"),
    ("bills from 2026-09-01 to 2026-09-15", "2026-09-01", "2026-09-15"),
    ("in the past 10 days", "2026-10-22", "2026-10-31"),
    ("in the last two months", "2026-09-02", "2026-10-31"),
    ("deepfake bills in September", "2026-09-01", "2026-09-30"),
    ("in December", "2025-12-01", "2025-12-31"),  # a month not reached this year: last year's
    ("yesterday", "2026-10-30", "2026-10-30"),
])
def test_windows(q, start, end):
    w = parse_window(q, TODAY)
    assert (w.start.isoformat(), w.end.isoformat()) == (start, end)


def test_no_window_in_ordinary_questions():
    for q in ("What's happening with deepfakes?", "Which bills address AI in arbitration?", "Summarize H.R. 9715"):
        assert parse_window(q, TODAY) is None
    assert default_window(TODAY).start.isoformat() == "2026-10-02"


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    s = service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")
    s.today = TODAY
    return s


def test_routing_time_questions(state):
    r = router.route("Which deepfake bills moved this week?", state)
    assert r["type"] == "recent" and r["window"]["start"] == "2026-10-26"
    assert "week" not in r["subject_text"] and "deepfake" in r["subject_text"]
    assert router.route("What's new recently?", state)["type"] == "recent"
    assert router.route("Summarize H.R. 9715", state)["type"] == "bill"  # a named bill stays a bill question


def test_activity_in_a_month_is_listed_newest_first_and_cited(state):
    r = service.ask(state, "What happened in September?")
    assert r["type"] == "recent" and r["findings"][0].startswith("Bills are as current as the newest data loaded, retrieved October 10, 2026")
    assert r["findings"][1].startswith("7 loaded bills had activity in September 2026: 2 newly introduced, 5 earlier bills acted on")
    assert len(r["sentences"]) == 7 and all(s["cites"] for s in r["sentences"])
    dates = [r["citations"][s["cites"][0]] for s in r["sentences"]]
    assert dates and r["sentences"][0]["text"].startswith("S. 2938")  # September 30: the newest
    view = P.build(state, r, 0.1)
    assert len(view["cards"]) == 7


def test_a_window_with_nothing_says_so(state):
    r = service.ask(state, "What's new this week?")
    assert r["sentences"] == [] and any(f.startswith("No loaded bill had activity this week") for f in r["findings"])


def test_no_window_named_uses_the_stated_default(state):
    r = service.ask(state, "What's new recently?")
    assert any("No time named: showing in the past 30 days" in n for n in r["notes"])


# Version history ----------------------------------------------------------------------------------

@pytest.fixture()
def versioned(tmp_path):
    with State(tmp_path / "s.db") as st:
        store = RecordStore(tmp_path / "r")
        p = Processor(st, store)
        v1 = record([AI_1, AI_2])
        v1["source"]["bill_text"] = "doc 1"
        p.process(v1)
        v2 = record([AI_1, AI_2.replace("shall not deploy", "shall not sell or deploy")], version="amended", doc=2)
        v2["source"]["bill_text"] = "doc 2"
        v2["introduced_date"] = "2026-01-05"
        v2["versions"] = [{"version": "introduced", "version_id": "us-ca/2025-2026/ab/9/v/1", "date": "2026-01-05",
                           "source_url": "", "content_hash": None},
                          {"version": "amended", "version_id": "us-ca/2025-2026/ab/9/v/2", "date": "2026-10-28",
                           "source_url": "", "content_hash": "sha256:x"}]
        v2["latest_action"] = {"date": "2026-10-28", "text": "From committee: amend, and do pass"}
        rec, _ = p.process(v2)
    g = Graph()
    kg.add_bill(g, rec, {}, None, {})
    return g, rec


def test_profile_and_card_show_versions_and_changed_sections(versioned):
    g, rec = versioned
    p = B.profile(g, rec["id"])
    assert [(v["name"], v["date"]) for v in p["versions"]] == [("introduced", "2026-01-05"), ("amended", "2026-10-28")]
    assert {x["section"]: x["change"] for x in p["provisions"]} == {"Sec. 2": "unchanged", "Sec. 3": "changed"}
    last = B.blurb(p)[-1]
    assert last["text"] == ("It has 2 text versions: introduced (January 5, 2026), then amended (October 28, 2026); "
                            "in the latest, Sec. 3 changed.")
    assert last["cites"] == [next(x["id"] for x in p["provisions"] if x["section"] == "Sec. 3")]


def test_recent_answer_reports_a_new_version_and_what_changed(versioned):
    g, rec = versioned
    ctx = SimpleNamespace(graph=g, bills=[{"id": rec["id"], "bill": rec["bill"], "jurisdiction": "US-CA"}],
                          today=TODAY, semantic=None, matcher=None)
    ans = A.Answer("what changed this week?", {})
    A._recent(ans, ctx, {"window": parse_window("this week", TODAY).as_dict()}, ["US-CA"])
    fact = next(iter(ans.citations.values()))["fact"]
    assert "a new text version (amended) on October 28, 2026" in fact and "changed in it: Sec. 3" in fact
    assert next(iter(ans.citations)).endswith("/sec-3")  # cited to the section that changed
