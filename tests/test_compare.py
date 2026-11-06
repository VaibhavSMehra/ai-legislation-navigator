"""Chat step 5: places side by side. A bill's stage reads state status wording (law / vetoed /
failed); a place comparison gives one column per place, every cell cited. Codes-only public graph
(federal bills); state statuses are faked where a test needs them. No model is called."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import presentation, service
from navigator.slice import answer as A
from navigator.slice import bills as B
from navigator.slice import landscape as LS

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")


@pytest.mark.parametrize("action,stage", [
    ("Chaptered by Secretary of State. Chapter 138, Statutes of 2025.", "Enacted"),
    ("Signed by Governor; effective September 1, 2025", "Enacted"),
    ("Became Public Law No: 119-12.", "Enacted"),
    ("Vetoed by Governor.", "Vetoed"),
    ("Died in committee", "Failed"),
    ("Passed House", "Passed one chamber"),
    ("Referred to the Committee on Judiciary.", "Introduced"),
])
def test_stage_reads_state_status_wording(action, stage):
    assert LS.stage(action) == stage


def test_record_sentence_says_vetoed():
    p = {"bill": "CA SB 7", "title": "To regulate AI.", "chamber": "", "introduced": "", "sponsors": [],
         "committees": [], "stage": "Vetoed", "summary": None, "provisions": [{"id": "x/sec-1", "section": "SEC. 1."}], "versions": []}
    assert "It was vetoed" in B.blurb(p)[0]["text"]


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


@needs_graph
def test_a_place_column_counts_status_and_cites_every_cell(state, monkeypatch):
    provs = [c for c in ("us-fed/119/hr/9715/sec-2", "us-fed/119/s/3193/sec-2", "us-fed/119/hr/6266/sec-2")]
    actions = {"us-fed/119/hr/9715": "Became Public Law No: 119-99.", "us-fed/119/s/3193": "Vetoed by President."}
    monkeypatch.setattr(A, "_latest", lambda ctx, b: actions.get(b, "Referred to committee."))
    ans = A.Answer("q", {})
    cells = A._place_column(ans, state, provs, LS.compute(state.graph, provs))
    assert list(cells) == list(A.PLACE_ROWS)
    assert cells["In force (law)"]["text"] == "1: H.R. 9715" and cells["In force (law)"]["cites"] == [provs[0]]
    assert cells["In force (law)"]["items"] == [{"text": "H.R. 9715", "cites": [provs[0]]}]  # every law, each cited
    assert cells["Pending"]["text"] == "1: H.R. 6266"
    assert cells["Vetoed or failed"]["text"] == "1: S. 3193"
    assert cells["Bills on the subject"]["text"] == "3 bills, 3 sections"
    cited = {c for cell in cells.values() for c in cell["cites"]}
    assert cited and cited <= set(ans.cell_citations)  # every cited section gets its bill a card


@needs_graph
def test_an_empty_place_says_so():
    ans = A.Answer("q", {})
    cells = A._place_column(ans, None, [], None)
    assert cells["Bills on the subject"]["text"] == "Nothing loaded on this subject"
    assert all(not c["cites"] for c in cells.values())


@needs_graph
def test_the_table_reaches_the_view_with_numbered_marks(state):
    r = service.ask(state, "Which bills address AI in arbitration?")
    cites = list(r["citations"])[:2]
    r["places"] = {"subject": "arbitration", "columns": ["U.S. federal", "California"],
                   "rows": [{"label": "In force (law)", "cells": [{"text": "1: H.R. 9715", "cites": cites[:1]},
                                                                   {"text": "None loaded", "cites": []}]}]}
    view = presentation.build(state, r, 0.1)
    row = view["compare"]["rows"][0]
    assert row["cells"][1]["marks"] == [] and len(row["cells"][0]["marks"]) == 1
    assert row["cells"][0]["marks"][0] in {x["n"] for c in view["cards"] for x in c["rows"]}


# Step 7: restrictive / enabling / both ----------------------------------------------------------

@pytest.mark.parametrize("forces,split", [
    ({"restrictive"}, "restrictive"), ({"obligative", "constraintive"}, "restrictive"),
    ({"generative"}, "enabling"), ({"obligative", "generative"}, "both"),
    ({"clarificative", "amendatory"}, None), (set(), None),
])
def test_each_provision_counts_once(forces, split):
    assert LS.split_of(forces) == split


def test_effect_phrase():
    assert LS.effect_phrase({"restrictive": 12, "enabling": 0, "both": 3}) == "12 restrictive, 3 both"
    assert LS.effect_phrase({}) == "No restricting or enabling sections"


@needs_graph
def test_landscape_counts_split_three_ways_without_overlap(state):
    r = service.ask(state, "Give me the landscape of data privacy")
    e = r["landscape"]["effect"]
    assert e["restrictive"] + e["both"] == e["restrict"] and e["enabling"] + e["both"] == e["enable"]
    assert any("only restrict" in s["text"] and "do both" in s["text"] for s in r["sentences"])
    card = presentation.build(state, r, 0.1)["cards"][0]
    assert set(card["effect"]) <= set(LS.SPLIT) and sum(card["effect"].values()) <= card["sections"]


@needs_graph
def test_counting_every_bill_includes_sections_without_a_topic_label(state):
    labeled = LS.scope_all(state.graph, ["US-federal"])
    every = LS.scope_all(state.graph, ["US-federal"], labeled=False)
    assert set(labeled) <= set(every) and len(every) >= len(labeled)


def test_a_stopped_bill_is_not_counted_as_advanced():
    data = {"bills": 5, "provisions": 5, "by_topic": [], "by_chamber": [], "by_month": [], "top_bills": [],
            "companion_pairs": [], "effect": {k: {"provisions": 0, "examples": []} for k in
                                              ("restrict", "enable", "restrictive", "enabling", "both")},
            "by_stage": [{"key": "Introduced", "count": 1, "provisions": ["a"]}, {"key": "Enacted", "count": 1, "provisions": ["b"]},
                         {"key": "Failed", "count": 3, "provisions": ["c"]}]}
    text = str(LS.facts(data, "AI"))
    assert "1 of the 5 bills have advanced" in text and "4 of the 5" not in text
