"""Bill profiles and summaries, the "bill" request type, and how answers are laid out (lede, bill
cards, numbered citations). Codes-only public graph, provider "none"."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app import presentation as P
from app import router, service
from navigator.slice import bills as B
from navigator.slice import landscape as LS
from navigator.slice.matcher import Matcher

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
LOADED = SimpleNamespace(bills=[{"bill": b} for b in ("H.R. 9715", "S. 3193", "H.R. 6266")],
                         matcher=Matcher.from_markdown(ROOT / "data" / "vocabulary.md"))


def test_sponsor_names_and_dates_read_naturally():
    assert B.sponsor_name("Rep. Schweikert, David [R-AZ-1]") == "Rep. David Schweikert (R-AZ)"
    assert B.sponsor_name("Sen. Curtis, John R. [R-UT]") == "Sen. John Curtis (R-UT)"
    assert B.sponsor_name("Rep. Begich, Nicholas [R-AK-At Large]") == "Rep. Nicholas Begich (R-AK)"
    assert B.sponsor_name("Someone odd") == "Someone odd"
    assert B.nice_date("2026-07-15") == "July 15, 2026"


@pytest.mark.parametrize("q,kind,bills", [
    ("Summarize H.R. 9715", "bill", ["H.R. 9715"]),
    ("What does S 3193 do?", "bill", ["S. 3193"]),
    ("Compare H.R. 6266 and S. 3193", "comparison", ["H.R. 6266", "S. 3193"]),
])
def test_router_bill_questions(q, kind, bills):
    r = router.route(q, LOADED)
    assert r["type"] == kind and r["bills"] == bills


def test_unloaded_bill_gets_a_plain_answer():
    r = router.route("Tell me about H.R. 99999", LOADED)
    assert r["unknown_bills"] == ["H.R. 99999"] and "isn't among the 3 loaded federal bills" in r["missing"]


def test_landscape_wording_agrees_in_number():
    assert LS._stage_phrase("Enacted", 1) == "1 has become law"
    assert LS._stage_phrase("Reported by committee", 2) == "2 have been reported by committee"
    assert LS._join(["a", "b", "c"]) == "a, b and c" and LS._month("2025-07") == "July 2025"


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


def _markers_resolve(view):
    rows = {x["n"] for c in view["cards"] for x in c["rows"]}
    marks = {m for s in view["lede"] for m in s["marks"]}
    marks |= {m for c in view["cards"] for s in c["summary"] + ([c["record"]] if c["record"] else []) for m in s["marks"]}
    return marks <= rows and rows == set(range(1, len(rows) + 1))


@needs_graph
def test_bill_question_gives_its_profile(state):
    r = service.ask(state, "Summarize H.R. 9715")
    assert r["type"] == "bill" and r["sentences"] and all(s["cites"] for s in r["sentences"])
    assert any("Rep. David Schweikert (R-AZ)" in s["text"] for s in r["sentences"])
    view = P.build(state, r, 0.1)
    assert [c["bill"] for c in view["cards"]] == ["H.R. 9715"] and _markers_resolve(view)
    assert {x["id"] for x in view["cards"][0]["rows"]} == {"us-fed/119/hr/9715/sec-2"}


@needs_graph
def test_lookup_layout_lede_and_cards(state):
    r = service.ask(state, "Which bills address AI in arbitration?")
    view = P.build(state, r, 0.1)
    assert view["lede"][0]["text"].startswith("13 loaded bills have 14 sections on arbitration")
    assert sum(c["featured"] for c in view["cards"]) == P.FEATURED and len(view["cards"]) == 13
    assert view["cards"][0]["bill"] == "H.R. 9715" and _markers_resolve(view)
    assert all(x["deep_link"] for c in view["cards"] for x in c["rows"])
    assert all(c["record"] and c["sponsor"] for c in view["cards"])


@needs_graph
def test_landscape_layout_keeps_the_narrative_and_features_top_bills(state):
    r = service.ask(state, "Give me the landscape of data privacy")
    view = P.build(state, r, 0.1)
    assert [s["text"] for s in view["lede"]] == [s["text"] for s in r["sentences"]]
    assert [c["id"] for c in view["cards"][:3]] == [t["id"] for t in r["landscape"]["top_bills"][:3]]
    assert _markers_resolve(view)
    text = " ".join(s["text"] for s in view["lede"])
    assert "early-stage" in text and "(bills per topic)" not in text


@needs_graph
def test_summaries_when_built_are_cited_to_their_own_bill(state):
    with_summary = [b["id"] for b in state.bills if B.profile(state.graph, b["id"])["summary"]]
    if not with_summary:
        pytest.skip("bill summaries not built (scripts/slice_llm.py summarize)")
    for bid in with_summary[:20]:
        p = B.profile(state.graph, bid)
        own = {x["id"] for x in p["provisions"]}
        assert p["summary"]["sentences"] and all(set(s["provisions"]) <= own for s in p["summary"]["sentences"])
