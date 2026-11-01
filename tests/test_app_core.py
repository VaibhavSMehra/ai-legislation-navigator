"""Web app core with provider "none": rule-based router, templated sentences, service JSON, review."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import llm, router, service
from navigator.slice import answer as A
from navigator.slice.matcher import Matcher

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
ARB = "Which federal bills address AI in arbitration or dispute resolution?"
SEC2 = "us-fed/119/hr/9715/sec-2"

STATE = SimpleNamespace(bills=[{"bill": b} for b in ("H.R. 6266", "S. 3193", "H.R. 9715")],
                        matcher=Matcher.from_markdown(ROOT / "data" / "vocabulary.md"))


def test_request_types_from_keywords_and_bill_numbers():
    assert router.route("Compare H.R. 6266 versus S. 3193", STATE)["type"] == "comparison"
    assert router.route("What do HR 6266 and s3193 say?", STATE)["bills"] == ["H.R. 6266", "S. 3193"]
    assert router.route("What do HR 6266 and s3193 say?", STATE)["type"] == "comparison"  # two bills
    assert router.route("How have H05 bills changed over time?", STATE)["type"] == "trend"
    assert router.route("Which bills address deepfakes?", STATE)["type"] == "lookup"


def test_jurisdictions_names_abbreviations_and_states():
    assert router.route("Which states restrict AI in arbitral decision-making?", STATE)["jurisdictions"] == ["states"]
    assert "california" in router.route("Does CA regulate deepfakes?", STATE)["jurisdictions"]
    assert router.route("What is in the federal bills?", STATE)["jurisdictions"] == ["federal"]
    assert router.route("Tell us about deepfakes in Oregon", STATE)["jurisdictions"] == ["oregon"]  # not "us"
    assert router.route("Is AI regulated IN this bill?", STATE)["jurisdictions"] == []  # IN is ambiguous


def test_subject_from_codes_rules_and_vocabulary_not_ai_itself():
    r = router.route(ARB, STATE)
    assert r["codes"] == ["H05", "H06"] and r["missing"] == ""
    assert router.route("Which bills mention deepfakes?", STATE)["keywords"] == ["deepfakes"]
    assert router.route("Which bills are about B04?", STATE)["codes"] == ["B04"]
    vague = router.route("Which bills address AI?", STATE)
    assert vague["keywords"] == [] and vague["codes"] == [] and vague["missing"]
    assert router.route("Which enacted bills mention chatbots?", STATE)["status"] == "enacted"


def test_provider_defaults_to_none(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert llm.provider_name() == "none" and isinstance(llm.get_provider(STATE), llm.RuleProvider)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    with pytest.raises(ValueError):
        llm.provider_name()


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


@needs_graph
def test_public_graph_is_codes_only(state):
    assert state.codes_only and set(A.code_titles(state.graph).values()) == {""}


@needs_graph
def test_acceptance_federal_arbitration_question(state):
    r = service.ask(state, ARB, "legal")
    assert r["provider"] == "none" and r["type"] == "lookup"
    c = r["citations"][SEC2]
    assert c["chip"] == "US H.R. 9715 · Sec. 2"
    assert c["official_url"] == "https://www.congress.gov/bill/119th-congress/house-bill/9715"
    assert c["deep_link"].startswith(c["official_url"] + "/text#:~:text=")
    assert [l["code"] for l in r["labels"][SEC2]] == ["H05"] and r["labels"][SEC2][0]["title"] == ""
    assert [x["label"] for x in r["readings"][SEC2]] == ["A", "B"]
    assert all(x["note"] == "placeholder - not TORF" for x in r["readings"][SEC2])
    assert r["sentences"] and all(s["cites"] and all(i in r["citations"] for i in s["cites"]) for s in r["sentences"])
    assert all("[cite:" not in s["text"] for s in r["sentences"])
    assert {"H.R. 4640", "S. 4855"} <= {c["bill"] for c in r["citations"].values()}


@needs_graph
def test_every_template_sentence_passes_the_verifier(state):
    bills = {b["bill"]: b["id"] for b in state.bills}
    for q in (ARB, "Compare H.R. 6266 and S. 3193", "How have H05 and A04 bills trended over time?",
              "Which bills mention deepfakes?"):
        ans = A.ask(q, state, llm.RuleProvider(state, "gr"))
        assert ans.sentences and not ans.rejected, q
        assert A.verify(ans.sentences, set(ans.citations) | {i for v in ans.citations.values()
                                                             for i in v.get("also", [])}, bills)[1] == []


@needs_graph
def test_profiles_change_wording_not_facts(state):
    by = {p: service.ask(state, ARB, p) for p in ("gr", "legal", "tl")}
    assert len({tuple(sorted(r["citations"])) for r in by.values()}) == 1
    first = {p: r["sentences"][0]["text"] for p, r in by.items()}
    assert "Latest action" in first["gr"] and "Legal effect: " in first["legal"] and "Introduced" in first["tl"]
    assert "generative" not in first["legal"]  # internal category names are translated


@needs_graph
def test_states_question_and_follow_ups(state):
    r = service.ask(state, "Which states restrict AI in arbitral decision-making?")
    assert "Only U.S. federal bills are loaded so far" in r["notes"][0]
    # Not an empty answer: the finding says state bills aren't loaded, then the closest federal ones.
    assert r["findings"][0].startswith("State bills aren't loaded yet") and r["sentences"]
    assert service.ask(state, "What about it?")["follow_up"]
    trend = service.ask(state, "How has deepfake legislation trended over time?")
    if state.semantic is None:  # no topic code named and none matched: ask for one
        assert trend["follow_up"].startswith("Trends")
    else:  # the local embeddings match "deepfake" to topic codes, so the trend is counted
        assert trend["type"] == "trend" and trend["sentences"] and not trend["follow_up"]


@needs_graph
def test_comparison_grid_every_cell_cited(state):
    r = service.ask(state, "Compare H.R. 6266 and S. 3193")
    cells = [c for row in r["grid"] for cs in row["cells"].values() for c in cs]
    assert len(r["grid"]) == 2 and cells and all(c["cite"] in r["citations"] for c in cells)


@needs_graph
def test_toggle_enacted_only(state):
    r = service.ask(state, ARB, overrides={"status": "enacted"})
    assert r["defaults"]["status"] == "enacted" and "Status: enacted only." in r["notes"]


@needs_graph
def test_review_decision_round_trip(state):
    items = service.review_items(state)
    assert [i["id"] for i in items] == [SEC2] and [r["method"] for r in items[0]["readings"]] == ["hand-written"] * 2
    with pytest.raises(ValueError):
        service.decide(state, SEC2, "A", "", [SEC2])  # rationale required
    with pytest.raises(ValueError):
        service.decide(state, SEC2, "A", "why", ["us-fed/119/hr/1/sec-99"])  # unknown cited section
    out = service.decide(state, SEC2, "A", "Subsection (a)(1) lists research-type uses.", [SEC2], "tester")
    assert out["choice"] == "A" and service.review_items(state) == []
    rec = json.loads(state.decisions_path.read_text(encoding="utf-8").splitlines()[0])
    assert rec["cited"] == [SEC2]
    again = service.load(PUBLIC, decisions=state.decisions_path)  # replayed at startup
    assert service.review_items(again) == []
