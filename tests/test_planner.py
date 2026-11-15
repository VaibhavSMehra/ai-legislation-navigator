"""Conversational routing (app/planner.py) without the model: the rules' exact matches, validation of
a plan against the loaded bills, and the route a plan becomes. Model plans are given by hand."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from app import planner as P

TODAY = date(2026, 11, 4)
BILLS = [
    {"id": "us-ca/2025-2026/sb/574", "bill": "CA SB 574", "jurisdiction": "US-CA"},
    {"id": "us-ca/2025-2026/sb/53", "bill": "CA SB 53", "jurisdiction": "US-CA"},
    {"id": "us-tx/2025-2026/hb/149", "bill": "TX HB 149", "jurisdiction": "US-TX"},
    {"id": "us-tx/2025-2026/sb/574", "bill": "TX SB 574", "jurisdiction": "US-TX"},  # same number, two states
    {"id": "us-fed/119/hr/9715", "bill": "H.R. 9715", "jurisdiction": "US-federal"},
    {"id": "us-fed/119/hr/6371", "bill": "H.R. 6371", "jurisdiction": "US-federal"},
]


@pytest.fixture()
def state():
    return SimpleNamespace(bills=BILLS, today=TODAY, semantic=None,
                           matcher=SimpleNamespace(_raw=lambda text: []))


@pytest.mark.parametrize("q,expected", [
    ("Tell me about California SB 574", ["us-ca/2025-2026/sb/574"]),
    ("sb574 california", ["us-ca/2025-2026/sb/574"]),
    ("SB574 CA", ["us-ca/2025-2026/sb/574"]),
    ("What does TX HB 149 do?", ["us-tx/2025-2026/hb/149"]),
    ("hb149", ["us-tx/2025-2026/hb/149"]),  # one state has that number
    ("SB 574", []),  # two states do, and none is named
    ("Compare CA SB 574 and H.R. 9715", ["us-ca/2025-2026/sb/574", "us-fed/119/hr/9715"]),
    ("Compare HR9715 with sb 574 in Texas", ["us-fed/119/hr/9715", "us-tx/2025-2026/sb/574"]),
    ("What changed since July 1, 2026?", []),
])
def test_rules_find_bill_numbers_in_any_format(state, q, expected):
    assert P.exact(q, state, TODAY).bills == expected


def test_rules_find_places_dates_and_advice_questions(state):
    ex = P.exact("Can we use AI in hiring in Illinois since July 1, 2026?", state, TODAY)
    assert ex.places == ["illinois"] and ex.advice
    assert ex.window.start == date(2026, 7, 1)
    assert not P.exact("Must arbitrators disclose the AI model?", state, TODAY).advice


def test_a_plan_is_checked_against_the_graph(state):
    ex = P.exact("x", state, TODAY)
    v = P.validate({"intent": "compare", "topics": ["AI", "deepfakes", " hiring. "], "jurisdictions": ["TX", "Narnia", "states"],
                    "bills": ["CA SB 574", "S. 99999", "SB 574"], "status": "law", "since": "2026-07-01", "until": "2027-01-01"},
                   state, ex, TODAY)
    assert v["intent"] == "compare" and v["topics"] == ["deepfakes", "hiring"]
    assert v["jurisdictions"] == ["texas", "states"]  # Narnia isn't a place
    assert v["bills"] == ["us-ca/2025-2026/sb/574", "us-tx/2025-2026/sb/574"]  # "SB 574" read with the plan's Texas
    assert v["since"] == date(2026, 7, 1) and v["until"] == TODAY  # never past today
    assert P.validate({"intent": "dance", "status": "maybe", "since": "July"}, state, ex, TODAY) == {}
    assert P.validate(None, state, ex, TODAY) == {}


def test_the_model_cannot_drop_what_the_rules_found(state):
    r = P.to_route("sb574 california", state, plan={"intent": "lookup", "topics": [], "jurisdictions": ["Texas"],
                                                    "bills": [], "status": "any"}, today=TODAY)
    assert r["type"] == "bill" and r["bills"] == ["CA SB 574"] and r["jurisdictions"] == ["california"]


def test_topics_replace_the_rules_subject_words(state):
    q = "What does the landscape of AI in education look like?"
    r = P.to_route(q, state, plan={"intent": "landscape", "topics": ["education"], "jurisdictions": [], "bills": [],
                                   "status": "any"}, today=TODAY)
    assert r["type"] == "landscape" and r["subject_text"] == "education" and "look" not in r["subject_shown"]


def test_out_of_scope_and_advice(state):
    r = P.to_route("What's the weather in Chicago today?", state,
                   plan={"intent": "out_of_scope", "topics": [], "jurisdictions": [], "bills": [], "status": "any"}, today=TODAY)
    assert r["type"] == "out_of_scope" and not r["bills"] and not r["jurisdictions"]
    r = P.to_route("Can we use AI to screen job applicants?", state,
                   plan={"intent": "lookup", "topics": ["screening job applicants"], "jurisdictions": [], "bills": [],
                         "status": "any"}, today=TODAY)
    assert r["advice"] and r["subject_text"] == "screening job applicant hiring"  # folded words, plus the expand rule
    assert "use" not in r["subject_shown"].split()


def test_plans_that_cannot_run_are_read_the_closest_way(state):
    r = P.to_route("Compare it", state, plan={"intent": "compare", "topics": [], "jurisdictions": ["Texas"],
                                              "bills": [], "status": "any"}, today=TODAY)
    assert r["type"] == "landscape" and r["overall"]  # one place, no subject: its landscape
    r = P.to_route("Tell me about it", state, plan={"intent": "bill", "topics": ["deepfakes"], "jurisdictions": [],
                                                    "bills": [], "status": "any"}, today=TODAY)
    assert r["type"] == "lookup"


def test_follow_ups_use_the_earlier_turns(state):
    """The model resolves "the second one" from the turn text it's shown; code checks the bill exists."""
    turns = [{"question": "Which bills limit AI in hiring?", "plan": {"intent": "lookup", "topics": ["hiring"]},
              "bills": ["CA SB 574", "H.R. 6371"]}]
    text = P.user_prompt("Tell me more about the second one", turns, P.exact("x", state, TODAY), {})
    assert "2. H.R. 6371" in text and text.endswith("Plan:")
    r = P.to_route("Tell me more about the second one", state, turns,
                   plan={"intent": "bill", "topics": [], "jurisdictions": [], "bills": ["H.R. 6371"], "status": "any"},
                   today=TODAY)
    assert r["type"] == "bill" and r["bills"] == ["H.R. 6371"]


def test_without_the_model_the_rules_route(state, monkeypatch):
    class Down:
        def plan(self, user):
            raise ConnectionError("ollama is not running")
    monkeypatch.setattr(P, "planner", lambda: Down())
    r = P.route("sb574 california", state)
    assert r["plan_source"] == "rules" and r["type"] == "bill" and r["bills"] == ["CA SB 574"]


def test_the_prompt_stays_small_enough_for_the_chat_context():
    # ~3 characters per token for this text; the chat context is 4096 tokens with 200 for output.
    assert len(P.system_prompt()) / 3 < 2500


def test_several_topics_get_one_search_each(state):
    r = P.to_route("Which bills address deepfakes and hiring?", state,
                   plan={"intent": "lookup", "topics": ["deepfakes", "hiring"], "jurisdictions": [], "bills": [],
                         "status": "any"}, today=TODAY)
    assert [t["subject_shown"] for t in r["topic_routes"]] == ["deepfakes", "hiring"]
    assert [t["subject_text"] for t in r["topic_routes"]] == ["deepfake", "hiring"]
    one = P.to_route("Which bills address deepfakes?", state,
                     plan={"intent": "lookup", "topics": ["deepfakes"], "jurisdictions": [], "bills": [], "status": "any"},
                     today=TODAY)
    assert "topic_routes" not in one


def test_now_questions_and_status_are_carried_to_the_answer(state):
    r = P.to_route("What AI laws apply to businesses in Illinois right now?", state,
                   plan={"intent": "lookup", "topics": ["businesses"], "jurisdictions": ["Illinois"], "bills": [],
                         "status": "law"}, today=TODAY)
    assert r["now"] and r["status_wanted"] == "any" and r["status"] == "any"  # split, not filtered
    r = P.to_route("Which California AI bills were vetoed?", state,
                   plan={"intent": "lookup", "topics": [], "jurisdictions": ["California"], "bills": [],
                         "status": "vetoed"}, today=TODAY)
    assert not r["now"] and r["status_wanted"] == "vetoed" and r["type"] == "landscape" and r["overall"]


def test_take_effect_questions_ask_about_enacted_law(state):
    r = P.to_route("When does Texas's AI law take effect?", state,
                   plan={"intent": "lookup", "topics": [], "jurisdictions": ["Texas"], "bills": [], "status": "any"},
                   today=TODAY)
    assert r["status_wanted"] == "law"


@pytest.mark.parametrize("q,advice", [
    ("Can an arbitrator use AI to draft an award?", True), ("Are mediators allowed to use ChatGPT?", True),
    ("May the parties rely on AI-generated evidence?", True), ("Can we use AI to screen applicants?", True),
    ("Is it legal for us to use AI in hiring?", True), ("What AI bills does Texas have?", False),
    ("How will SB 574 affect AI use by arbitrators?", False), ("Which bills require disclosure of AI use?", False)])
def test_questions_about_what_someone_may_do_get_the_legal_information_note(q, advice):
    from app.planner import ADVICE
    assert bool(ADVICE.search(q)) is advice


def test_a_bill_number_that_is_not_loaded_is_said_plainly(state):
    assert P.exact("What does Texas HB 99999 say?", state, TODAY).unknown == ["HB 99999"]
    assert P.exact("What does TX HB 149 do?", state, TODAY).unknown == []
    assert P.exact("Is there a 5 year plan for AI in 2026?", state, TODAY).unknown == []
    assert P.exact("SB 574", state, TODAY).unknown == []  # loaded in two states: ambiguous, not unknown
    r = P.to_route("What does Texas HB 99999 say?", state,
                   plan={"intent": "bill", "topics": [], "jurisdictions": ["Texas"], "bills": [], "status": "any"},
                   today=TODAY)
    assert r["missing"].startswith("Texas HB 99999 isn't among the 2 loaded bills for Texas")
    assert r["unknown_bills"] == ["HB 99999"]
    r = P.to_route("What do Texas bills say about deepfakes?", state,
                   plan={"intent": "lookup", "topics": ["deepfakes"], "jurisdictions": ["Texas"], "bills": [],
                         "status": "any"}, today=TODAY)
    assert not r["missing"]


def test_west_virginia_is_not_also_virginia():
    from app import router
    r = router.rules()
    amb = set(r["ambiguous_abbreviations"])
    assert router.jurisdictions_in("What AI bills does West Virginia have?", router.names(), amb) == ["west virginia"]
    assert set(router.jurisdictions_in("Compare Virginia and West Virginia", router.names(), amb)) == \
        {"virginia", "west virginia"}
    assert router.jurisdictions_in("What AI bills does Virginia have?", router.names(), amb) == ["virginia"]


def test_a_state_named_in_words_with_its_own_number_format(state):
    s = SimpleNamespace(**{**state.__dict__, "bills": BILLS + [
        {"id": "us-dc/2025-2026/pr26/78", "bill": "DC PR 26-0078", "jurisdiction": "US-DC"}]})
    ex = P.exact("What does the District of Columbia PR 26-0078 do?", s, TODAY)
    assert ex.bills == ["us-dc/2025-2026/pr26/78"] and ex.unknown == []
