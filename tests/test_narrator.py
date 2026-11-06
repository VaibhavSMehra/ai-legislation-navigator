"""Chat step 3: in conversational mode the local model writes the answer from the cited facts, and
code checks it (fact markers become cite tags; numbers must come from the cited facts). The model
is replaced by a fake client; no model is called."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import narrator as N, presentation, service
from navigator.llm.ollama_client import CallResult, OllamaError

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
ARB = "Which federal bills address AI in arbitration or dispute resolution?"
FACTS = [{"cite": "us-fed/119/hr/9715/sec-2", "fact": "H.R. 9715 Sec. 2 (Use of AI in arbitration) is labeled H05."},
         {"cite": "us-fed/119/s/3193/sec-2", "fact": 'S. 3193 Sec. 2 mentions "arbitration" within 30 days.'},
         {"cite": "us-ca/2025-2026/sb/7/sec-1", "fact": "CA SB 7 and CA SB 11 both mention it.",
          "also": ["us-ca/2025-2026/sb/11/sec-1"]}]


def test_fact_markers_become_cite_tags():
    assert N.tagged("H.R. 9715 sets rules for AI in arbitration [1].", FACTS) == \
        "H.R. 9715 sets rules for AI in arbitration. [cite:us-fed/119/hr/9715/sec-2]"
    both = N.tagged("Two California bills mention it [3]", FACTS)
    assert both.endswith("it. [cite:us-ca/2025-2026/sb/7/sec-1] [cite:us-ca/2025-2026/sb/11/sec-1]")
    assert N.tagged("No marker at all.", FACTS) == ""
    assert N.tagged("A fact that doesn't exist [9].", FACTS) == ""


def test_several_sentences_in_one_string_are_split():
    got = N.pieces("H.R. 9715 does X [1]. S. 3193 Sec. 2 does Y [2][1]. Trailing words")
    assert got == ["H.R. 9715 does X [1].", "S. 3193 Sec. 2 does Y [2][1]."]


def test_numbers_must_come_from_the_cited_facts():
    texts = {f["cite"]: f["fact"] for f in FACTS}
    b = N._bill
    assert N.grounded("S. 3193 requires notice within 30 days. [cite:us-fed/119/s/3193/sec-2]", texts, "q", b)
    assert not N.grounded("S. 3193 requires notice within 60 days. [cite:us-fed/119/s/3193/sec-2]", texts, "q", b)
    assert not N.grounded("H.R. 9715 Sec. 2 covers 30 states. [cite:us-fed/119/hr/9715/sec-2]", texts, "q", b)
    # a count of the bills it cites is fine, in digits or words; so is a number from the question
    two = "Two bills address it. [cite:us-fed/119/hr/9715/sec-2] [cite:us-fed/119/s/3193/sec-2]"
    assert N.grounded(two, texts, "q", b)
    assert not N.grounded(two.replace("Two", "Five"), texts, "q", b)
    assert N.grounded("Since 2024, H.R. 9715 is one of them. [cite:us-fed/119/hr/9715/sec-2]", texts, "since 2024?", b)


class FakeClient:
    model = "fake"

    def __init__(self, sentences=None, error=None):
        self.sentences, self.error = sentences, error

    def chat_json(self, system, user, schema, max_tokens, retries=1):
        if self.error:
            raise self.error
        return CallResult({"sentences": self.sentences}, "{}", 100, 20, 0.1, [])


class NoCache:
    def get(self, k):
        return None

    def put(self, k, v):
        pass


def _narrator(monkeypatch, client):
    n = N.Narrator.__new__(N.Narrator)
    n.client, n.cache, n.max_tokens, n.version, n.last_seconds = client, NoCache(), 220, "test", 0.0
    monkeypatch.setattr(N, "_narrator", n)
    return n


def test_write_keeps_grounded_sentences_only(monkeypatch):
    n = _narrator(monkeypatch, FakeClient(["H.R. 9715 sets AI rules for arbitration [1].",
                                           "S. 3193 gives 90 days [2].", "No marker."]))
    assert n.write("Which bills address arbitration?", FACTS) == \
        ["H.R. 9715 sets AI rules for arbitration. [cite:us-fed/119/hr/9715/sec-2]"]


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


@pytest.fixture
def conversational(monkeypatch):
    """Conversational mode with the plan from the rule router (the planner's model is 'down')."""
    from app import planner

    class Down:
        def plan(self, user):
            raise OllamaError("off")
    monkeypatch.setenv("CHAT_MODE", "conversational")
    monkeypatch.setattr(planner, "planner", lambda: Down())


@needs_graph
def test_conversational_answer_is_the_models_and_leads_the_view(state, monkeypatch, conversational):
    _narrator(monkeypatch, FakeClient(["The closest match addresses arbitration directly [1]."]))
    r = service.ask(state, ARB)
    assert r["narration"] == "provider"
    first = r["sentences"][0]
    assert first["text"] == "The closest match addresses arbitration directly." and first["cites"]
    view = presentation.build(state, r, 0.1)
    assert view["lede"][0]["text"] == first["text"]  # not the overview built for rules mode
    assert view["meta"]["chat_mode"] == "conversational"


@needs_graph
def test_model_failure_falls_back_to_templates(state, monkeypatch, conversational):
    _narrator(monkeypatch, FakeClient(error=OllamaError("Ollama call failed: ReadTimeout")))
    r = service.ask(state, ARB)
    assert r["narration"] == "fallback" and r["sentences"] and all(s["cites"] for s in r["sentences"])


def test_a_yes_or_no_verdict_is_dropped_and_comparisons_in_words_too():
    assert not N.allowed("Yes, AI can be used to screen job applicants. [cite:a]")
    assert not N.allowed("No, that is not allowed. [cite:a]")
    assert N.allowed("Nobody may use it without notice. [cite:a]")
    assert not N.allowed("Nevada has more bills than Montana. [cite:a]", places=True)
    assert not N.allowed("They have similar AI laws. [cite:a]", places=True)
    assert N.allowed("Nevada's laws include AB 325. [cite:a]", places=True)
    assert N.allowed("S. 4833 limits more than one practice. [cite:a]")  # outside a place comparison


def test_markers_inside_a_sentence_do_not_split_it():
    text = "TN HB 2052 [5] and TN SB 1998 [6] would address pricing [7]. OK HB 3959 defines it [8]."
    assert N.pieces(text) == ["TN HB 2052 [5] and TN SB 1998 [6] would address pricing [7].", "OK HB 3959 defines it [8]."]


def test_legal_conclusions_are_dropped_however_they_are_worded():
    for s in ("AI can be used to screen job applicants, as some bills discuss. [cite:a]",
              "Using AI to set prices is prohibited by several bills. [cite:a]", "That is not allowed. [cite:a]"):
        assert not N.allowed(s)
    assert N.allowed("H.R. 4640 would ban surveillance-based price setting. [cite:a]")
    assert N.allowed("CA SB 574 requires arbitrators to disclose their use of AI. [cite:a]")


def test_each_fact_shows_its_bills_status():
    assert "(bill status: pending)" in N.fact_lines([{"cite": "a", "fact": "H.R. 1 bans it.", "status": "pending"}])
    assert "status" not in N.fact_lines([{"cite": "a", "fact": "Counts."}])


@needs_graph
def test_the_model_is_told_each_bills_status(state, monkeypatch, conversational):
    seen = {}

    class Spy(FakeClient):
        def chat_json(self, system, user, schema, max_tokens, retries=1):
            seen["user"] = user
            return super().chat_json(system, user, schema, max_tokens, retries)

    _narrator(monkeypatch, Spy(["Some bills address arbitration [1]."]))
    service.ask(state, ARB)
    assert "(bill status: pending)" in seen["user"]


def test_a_claim_about_everything_loaded_is_dropped():
    assert not N.allowed("MD HB 895 is the only bill in force. [cite:a]")
