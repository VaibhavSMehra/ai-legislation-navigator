"""The Nov 6 demo test sheet, as tests: each question goes through app.service.ask on the exported
graph (data/graph.ttl, with its semantic index), and the checks look at what the UI shows: the
answer text and the bill cards (app.presentation.build), with their status.

Questions marked xfail fail today; the reason names the step of the fix plan expected to flip them.
Wording for S1, S2, S3, S7 and S8 isn't on the sheet given to Claude: replace it with the sheet's.

Local only: skipped without data/graph.ttl (gitignored, rebuilt by the pipeline). The graph takes
about 90 s to load; review decisions go to a temporary file (data/decisions.jsonl is never read).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "data" / "graph.ttl"
pytestmark = pytest.mark.skipif(not GRAPH.exists(), reason="no exported graph (data/graph.ttl)")

MOJIBAKE = re.compile("Ã|Â|â€|â\u0080|â\u0080")
LAW = {"Enacted", "Law", "law"}  # the card stage for a bill in force (wording may change in step 5)
LEGAL_NOTE = re.compile(r"legal information|not legal advice", re.I)
NOTHING = re.compile(r"nothing in the (database|loaded bills) matches", re.I)
CLOSEST = "Closest, not a match"


@pytest.fixture(scope="module")
def app_state(tmp_path_factory):
    from app import service
    old = os.environ.get("SEMANTIC_DIR")
    os.environ["SEMANTIC_DIR"] = str(ROOT / "data" / "semantic")  # the index built for this graph
    try:
        return service.load(GRAPH, decisions=tmp_path_factory.mktemp("demo") / "decisions.jsonl")
    finally:
        if old is None:
            os.environ.pop("SEMANTIC_DIR", None)
        else:
            os.environ["SEMANTIC_DIR"] = old


class Shown:
    """One answer as the UI shows it."""

    def __init__(self, state, question: str):
        from app import presentation, service
        self.r = service.ask(state, question)
        self.view = presentation.build(state, self.r, 0.0)
        self.cards = {c["id"]: c for c in self.view["cards"]}
        parts = [s["text"] for s in self.view["lede"]] + list(self.view["findings"]) + list(self.view["notes"])
        parts += [self.r.get("follow_up") or ""]
        for c in self.view["cards"]:
            parts += [c["title"], c["tagline"], c.get("stage", "")] + [s.get("text", "") for s in c["summary"]]
            parts += [row.get("quote") or "" for row in c["rows"]]
        self.text = "\n".join(p for p in parts if p)

    def law(self, bill_id: str) -> bool:
        return self.cards[bill_id].get("stage") in LAW

    def has(self, *bill_ids: str) -> bool:
        return all(b in self.cards for b in bill_ids)


def ask(state, q):
    return Shown(state, q)


SB574, HR9715 = "us-ca/2025-2026/sb/574", "us-fed/119/hr/9715"
VETOED = ["us-ca/2025-2026/sb/7", "us-ca/2025-2026/sb/11", "us-ca/2025-2026/ab/1064"]


def xfail(step: str, why: str):
    return pytest.mark.xfail(reason=f"{step}: {why}", strict=False)


@xfail("step 2", "SB 574's sections carry no H05/H06 label, so the arbitration subject misses it; "
       "and state 'Chaptered' bills show as Introduced (step 5)")
def test_D1_arbitral_decision_making(app_state):
    a = ask(app_state, "Which states restrict AI in arbitral decision-making?")
    assert a.has(SB574, HR9715)
    assert a.law(SB574) and not a.law(HR9715)


@xfail("step 6/1", "'California SB 574' isn't resolved to the bill (routed as a landscape); "
       "California text has mojibake (step 1)")
def test_D2_tell_me_about_sb574(app_state):
    a = ask(app_state, "Tell me about California SB 574")
    assert a.r["type"] == "bill" and a.r["route"].get("bill_id") == SB574
    assert not MOJIBAKE.search(a.text)


@xfail("step 5/6", "SB 53, SB 243 and HB 149 don't appear (place comparison shows only the closest "
       "bills); chaptered state bills aren't shown as law")
def test_D4_compare_california_and_texas_ai_laws(app_state):
    a = ask(app_state, "Compare California and Texas AI laws")
    assert a.has("us-ca/2025-2026/sb/53", "us-ca/2025-2026/sb/243", "us-tx/2025-2026/hb/149")
    assert not any(a.law(b) for b in VETOED if b in a.cards)
    assert a.law("us-ca/2025-2026/sb/53") and a.law("us-tx/2025-2026/hb/149")


def test_D5_landscape_of_ai_in_education(app_state):
    a = ask(app_state, "What is the landscape of AI in education?")
    assert any(not b.startswith("us-fed/") for b in a.cards), "no state bill in the landscape"
    assert "look like" not in a.text.lower()


@xfail("step 5", "vetoed vs law isn't shown for state bills")
def test_S1_california_deepfake_evidence(app_state):
    a = ask(app_state, "What California laws address deepfakes or AI-generated evidence in court?")
    assert a.has("us-ca/2025-2026/sb/11", SB574)
    assert not a.law("us-ca/2025-2026/sb/11") and a.law(SB574)


@xfail("step 4", "no relevance threshold: unrelated bills are presented as answers")
def test_S2_patentability(app_state):
    a = ask(app_state, "Can AI-generated inventions be patented?")
    assert NOTHING.search(a.text) and CLOSEST in a.text


@xfail("step 3/5", "Illinois bills have no sections; no In force / Pending split")
def test_S3_illinois_business(app_state):
    a = ask(app_state, "What AI laws apply to businesses in Illinois right now?")
    assert any(b.startswith("us-il/") for b in a.cards)
    assert "In force" in a.text and "Pending" in a.text


@xfail("step 6", "no legal-information note on 'can we' questions")
def test_S5_screen_job_applicants(app_state):
    a = ask(app_state, "Can we use AI to screen job applicants?")
    assert a.has("us-fed/119/hr/6371") or a.has("us-fed/119/s/4833")
    assert not MOJIBAKE.search(a.r["route"].get("subject_shown") or "")
    assert LEGAL_NOTE.search(a.text)


@xfail("step 2/4", "no threshold; SB 574 lacks the arbitration label")
def test_S7_arbitrators_disclose_model_and_prompt(app_state):
    a = ask(app_state, "Must arbitrators disclose the AI model and prompts they used?")
    assert NOTHING.search(a.text) and CLOSEST in a.text
    assert a.has(HR9715, SB574)


@xfail("step 4", "no relevance threshold")
def test_S8_ai_agents_as_corporate_entities(app_state):
    a = ask(app_state, "Can AI agents be treated as corporate entities?")
    assert NOTHING.search(a.text) and CLOSEST in a.text


@xfail("step 6", "'sb574' isn't recognized as a state bill number")
def test_E2_sb574_california(app_state):
    a = ask(app_state, "sb574 california")
    assert a.r["type"] == "bill" and a.r["route"].get("bill_id") == SB574


@xfail("step 5", "vetoed isn't a status the answer can filter on; the vetoed bills don't appear")
def test_E3_vetoed_california_bills(app_state):
    a = ask(app_state, "Which California AI bills were vetoed?")
    assert a.has(*VETOED)
    assert not a.has("us-ca/2025-2026/sb/53") and not a.has("us-ca/2025-2026/sb/243")


@xfail("step 5", "a Texas landscape is returned; effective dates aren't read from status text")
def test_E4_texas_effective_date(app_state):
    a = ask(app_state, "When does Texas's AI law take effect?")
    assert a.has("us-tx/2025-2026/hb/149")
    assert re.search(r"January 1, 2026|Jan\.? 1, 2026", a.text)


@xfail("step 4", "'today' is read as a time window; no out-of-scope answer")
def test_E6_weather_is_out_of_scope(app_state):
    a = ask(app_state, "What's the weather in Chicago today?")
    assert re.search(r"Navigator covers|out of scope", a.text, re.I) and not a.cards
