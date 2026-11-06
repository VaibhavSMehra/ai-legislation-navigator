"""The Nov 6 demo test sheet, as tests: each question goes through app.service.ask on the exported
graph (data/graph.ttl, with its semantic index), and the checks look at what the UI shows: the
answer text and the bill cards (app.presentation.build), with their status.

Every test runs in both chat modes: rules (CHAT_MODE=rules, the default) and conversational (the
local model reads the question into a plan, app/planner.py; skipped when Ollama isn't running).
@fails marks what fails today in each mode, with the step expected to flip it: "demo step n" is the
paused demo-sheet fix plan (pipeline-v2), "chat step n" the chat-v2 plan.
Wording for S1, S2, S3, S7 and S8 isn't on the sheet given to Claude: replace it with the sheet's.
The C tests are conversation follow-ups; the rules have no memory of earlier turns.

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

MODES = ("rules", "conversational")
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


def _ollama_up() -> bool:
    try:
        from app import planner
        planner.planner().client.check()
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture(autouse=True, params=MODES)
def mode(request, monkeypatch):
    """Runs the test in each chat mode and marks it xfail where @fails says it fails in that mode."""
    if request.param == "conversational" and not _ollama_up():
        pytest.skip("Ollama isn't running (conversational mode needs the local model)")
    monkeypatch.setenv("CHAT_MODE", request.param)
    why = getattr(request.function, "fails", {}).get(request.param)
    if why:
        request.applymarker(pytest.mark.xfail(reason=why, strict=False))
    return request.param


def fails(**why):
    """@fails(rules="demo step 2: ...", conversational="...")."""
    def mark(fn):
        fn.fails = why
        return fn
    return mark


class Shown:
    """One answer as the UI shows it."""

    def __init__(self, state, question: str, history=None):
        from app import presentation, service
        self.r = service.ask(state, question, history=history)
        self.turn = service.turn(state, self.r)
        self.view = presentation.build(state, self.r, 0.0)
        self.cards = {c["id"]: c for c in self.view["cards"]}
        parts = [s["text"] for s in self.view["lede"]] + list(self.view["findings"]) + list(self.view["notes"])
        parts += [self.r.get("follow_up") or ""]
        for c in self.view["cards"]:
            parts += [c["title"], c["tagline"], (c.get("pitch") or {}).get("text", ""), c.get("stage", "")] + [s.get("text", "") for s in c["summary"]]
            parts += [row.get("quote") or "" for row in c["rows"]]
        self.text = "\n".join(p for p in parts if p)

    def law(self, bill_id: str) -> bool:
        return self.cards[bill_id].get("stage") in LAW

    def has(self, *bill_ids: str) -> bool:
        return all(b in self.cards for b in bill_ids)


def ask(state, q, history=None):
    return Shown(state, q, history)


SB574, HR9715 = "us-ca/2025-2026/sb/574", "us-fed/119/hr/9715"
VETOED = ["us-ca/2025-2026/sb/7", "us-ca/2025-2026/sb/11", "us-ca/2025-2026/ab/1064"]
D1_WHY = ("demo step 2: SB 574's sections carry no H05/H06 label, so the arbitration subject misses it; "
          "and state 'Chaptered' bills show as Introduced (demo step 5)")
S7_WHY = "demo step 2/4: no threshold; SB 574 lacks the arbitration label"
NO_THRESHOLD = "demo step 4 / chat step 3: no relevance threshold; 'nothing matches' isn't said plainly"


@fails(rules=D1_WHY, conversational=D1_WHY)
def test_D1_arbitral_decision_making(app_state):
    a = ask(app_state, "Which states restrict AI in arbitral decision-making?")
    assert a.has(SB574, HR9715)
    assert a.law(SB574) and not a.law(HR9715)


@fails(rules="demo step 6: 'California SB 574' isn't resolved to the bill (routed as a landscape)")
def test_D2_tell_me_about_sb574(app_state):
    a = ask(app_state, "Tell me about California SB 574")
    assert a.r["type"] == "bill" and a.r["route"].get("bill_id") == SB574
    assert not MOJIBAKE.search(a.text)


def test_D4_compare_california_and_texas_ai_laws(app_state):
    a = ask(app_state, "Compare California and Texas AI laws")
    assert a.has("us-ca/2025-2026/sb/53", "us-ca/2025-2026/sb/243", "us-tx/2025-2026/hb/149")
    assert not any(a.law(b) for b in VETOED if b in a.cards)
    assert a.law("us-ca/2025-2026/sb/53") and a.law("us-tx/2025-2026/hb/149")


def test_D4b_a_place_comparison_gives_the_true_number_of_laws(app_state, mode):
    a = ask(app_state, "Compare Arkansas and Montana AI laws")
    rows = {r["label"]: r["cells"] for r in a.r["places"]["rows"]}
    assert rows["In force (law)"][0]["text"].startswith("4:") and rows["In force (law)"][1]["text"].startswith("9:")
    if mode == "rules":  # the templates print each place's fact as it stands
        assert any("In force: 9 bills" in s["text"] for s in a.r["sentences"])


def test_D5_landscape_of_ai_in_education(app_state):
    a = ask(app_state, "What is the landscape of AI in education?")
    assert any(not b.startswith("us-fed/") for b in a.cards), "no state bill in the landscape"
    assert "look like" not in a.text.lower()


def test_S1_california_deepfake_evidence(app_state):
    a = ask(app_state, "What California laws address deepfakes or AI-generated evidence in court?")
    assert a.has("us-ca/2025-2026/sb/11", SB574)
    assert not a.law("us-ca/2025-2026/sb/11") and a.law(SB574)


@fails(rules="demo step 4: no relevance threshold: unrelated bills are presented as answers", conversational=NO_THRESHOLD)
def test_S2_patentability(app_state):
    a = ask(app_state, "Can AI-generated inventions be patented?")
    assert NOTHING.search(a.text) and CLOSEST in a.text


@fails(rules="demo step 3/5: Illinois bills have no sections; no In force / Pending split",
       conversational="demo step 3: Illinois bills have no sections, so none is loaded (routing to Illinois and "
                      "the In force / Pending split work)")
def test_S3_illinois_business(app_state):
    a = ask(app_state, "What AI laws apply to businesses in Illinois right now?")
    assert any(b.startswith("us-il/") for b in a.cards)
    assert "In force" in a.text and "Pending" in a.text


@fails(rules="demo step 6: no legal-information note on 'can we' questions")
def test_S5_screen_job_applicants(app_state):
    a = ask(app_state, "Can we use AI to screen job applicants?")
    assert a.has("us-fed/119/hr/6371") or a.has("us-fed/119/s/4833")
    assert not MOJIBAKE.search(a.r["route"].get("subject_shown") or "")
    assert LEGAL_NOTE.search(a.text)


@fails(rules=S7_WHY, conversational=S7_WHY)
def test_S7_arbitrators_disclose_model_and_prompt(app_state):
    a = ask(app_state, "Must arbitrators disclose the AI model and prompts they used?")
    assert NOTHING.search(a.text) and CLOSEST in a.text
    assert a.has(HR9715, SB574)


@fails(rules="demo step 4: no relevance threshold", conversational=NO_THRESHOLD)
def test_S8_ai_agents_as_corporate_entities(app_state):
    a = ask(app_state, "Can AI agents be treated as corporate entities?")
    assert NOTHING.search(a.text) and CLOSEST in a.text


@fails(rules="demo step 6: 'sb574' isn't recognized as a state bill number")
def test_E2_sb574_california(app_state):
    a = ask(app_state, "sb574 california")
    assert a.r["type"] == "bill" and a.r["route"].get("bill_id") == SB574


@fails(rules="demo step 5: vetoed isn't a status the answer can filter on; the vetoed bills don't appear")
def test_E3_vetoed_california_bills(app_state):
    a = ask(app_state, "Which California AI bills were vetoed?")
    assert a.has(*VETOED)
    assert not a.has("us-ca/2025-2026/sb/53") and not a.has("us-ca/2025-2026/sb/243")


@fails(rules="demo step 5: a Texas landscape is returned; effective dates aren't read from status text")
def test_E4_texas_effective_date(app_state):
    a = ask(app_state, "When does Texas's AI law take effect?")
    assert a.has("us-tx/2025-2026/hb/149")
    assert re.search(r"January 1, 2026|Jan\.? 1, 2026", a.text)


@fails(rules="demo step 4: 'today' is read as a time window; no out-of-scope answer")
def test_E6_weather_is_out_of_scope(app_state):
    a = ask(app_state, "What's the weather in Chicago today?")
    assert re.search(r"Navigator covers|out of scope", a.text, re.I) and not a.cards


# Conversation follow-ups -----------------------------------------------------------------------

NO_MEMORY = "rules mode has no memory of earlier turns"


@fails(rules=NO_MEMORY)
def test_C1_what_about_texas(app_state):
    from app import planner
    first = ask(app_state, "What are California's deepfake bills?")
    a = ask(app_state, "What about Texas?", [first.turn])
    assert planner.place_codes(a.r["route"]["jurisdictions"]) == ["US-TX"]
    assert "deepfake" in a.r["route"]["subject_text"]
    assert a.cards and all(b.startswith("us-tx/") for b in a.cards)


@fails(rules=NO_MEMORY)
def test_C2_only_the_enacted_ones(app_state):
    first = ask(app_state, "Which bills limit AI in hiring?")
    a = ask(app_state, "Only the enacted ones", [first.turn])
    assert a.r["route"]["status"] == "enacted" and "hiring" in a.r["route"]["subject_text"]


@fails(rules=NO_MEMORY)
def test_C3_tell_me_more_about_the_second_one(app_state):
    first = ask(app_state, "Which bills limit AI in hiring?")
    second = first.turn["bills"][1]
    a = ask(app_state, "Tell me more about the second one", [first.turn])
    assert a.r["type"] == "bill" and a.r["route"]["bills"] == [second]


@fails(rules="rules mode searches a question's topics as one subject")
def test_C4_two_topics_are_searched_separately(app_state):
    a = ask(app_state, "Which bills address deepfakes and hiring?")
    subs = a.r["route"].get("topic_routes") or []
    assert len(subs) == 2
    found = {sub["subject_shown"]: [p for p, c in a.r["citations"].items() if c.get("topic") == sub["subject_shown"]]
             for sub in subs}
    assert all(found.values()), f"a topic found nothing of its own: {found}"
