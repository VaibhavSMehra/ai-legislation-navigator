"""Narration robustness: a failed or fully rejected narration falls back to cited template sentences,
failed model calls aren't cached, and model routing falls back to the rule router. No model is called."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import llm, service
from navigator.slice import answer as A
from navigator.slice import llm_tasks
from navigator.llm.ollama_client import CallResult, OllamaError

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
ARB = "Which federal bills address AI in arbitration or dispute resolution?"


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


class FakeModel(llm.RuleProvider):
    """Routes with rules; narrates with whatever the test supplies."""

    def __init__(self, state, narrate):
        super().__init__(state)
        self._narrate = narrate

    def narrate(self, question, facts):
        return self._narrate(facts)


def _all_cited(sentences, facts):
    ids = set(facts) | {i for v in facts.values() for i in v.get("also", [])}
    return sentences and all(A.CITE.findall(s) and set(A.CITE.findall(s)) <= ids for s in sentences)


@needs_graph
@pytest.mark.parametrize("narrate", [
    lambda facts: ["H.R. 9715 is about arbitration."],              # no cite
    lambda facts: ["Something [cite:us-fed/119/hr/1/sec-1]."],      # unknown node ID
    lambda facts: [],                                               # nothing
], ids=["uncited", "invented-id", "empty"])
def test_rejected_narration_falls_back_to_cited_templates(state, narrate):
    templates = llm.RuleProvider(state)
    ans = A.ask(ARB, state, FakeModel(state, narrate), fallback=lambda f: templates.narrate(ARB, f))
    assert ans.narration == "fallback" and _all_cited(ans.sentences, {**ans.citations})
    assert "us-fed/119/hr/9715/sec-2" in " ".join(ans.sentences)


@needs_graph
def test_narration_exception_falls_back(state):
    def boom(facts):
        raise OllamaError("Ollama call failed: ReadTimeout")
    templates = llm.RuleProvider(state)
    ans = A.ask(ARB, state, FakeModel(state, boom), fallback=lambda f: templates.narrate(ARB, f))
    assert ans.narration == "fallback" and _all_cited(ans.sentences, ans.citations)


@needs_graph
def test_good_narration_is_kept(state):
    first = lambda facts: [f"{facts[0]['fact']} [cite:{facts[0]['cite']}]"]  # noqa: E731
    ans = A.ask(ARB, state, FakeModel(state, first))
    assert ans.narration == "provider" and ans.rejected == []


@needs_graph
def test_service_reports_narration_mode(state):
    r = service.ask(state, ARB)
    assert r["narration"] == "provider" and all(s["cites"] for s in r["sentences"])


def test_failed_model_calls_are_not_cached(tmp_path, monkeypatch):
    t = llm_tasks.Tasks.__new__(llm_tasks.Tasks)
    t.model, t.last_raw = "qwen3:8b", ""
    t.cache = llm_tasks.DiskCache(tmp_path)
    calls = []

    class Client:
        def chat_json(self, system, user, schema, max_tokens):
            calls.append(1)
            return CallResult(None if len(calls) <= 2 else {"sentences": ["ok [cite:x]"]}, "not json", 1, 1, 0.1)
    t.client = Client()
    assert t.narrate("q", [{"cite": "x", "fact": "f"}]) == []           # two bad replies: nothing, not cached
    assert t.narrate("q", [{"cite": "x", "fact": "f"}]) == ["ok [cite:x]"]  # so the next ask calls the model again
    assert t.narrate("q", [{"cite": "x", "fact": "f"}]) == ["ok [cite:x]"] and len(calls) == 3  # now cached
    assert t.last_raw == "(cached)"


def test_narration_prompt_numbers_facts_with_node_ids():
    t = llm_tasks.Tasks.__new__(llm_tasks.Tasks)
    seen = {}
    t._call = lambda task, key, user, schema, n: seen.setdefault("user", user) and None
    t.narrate("q", [{"cite": "us-fed/119/hr/1/sec-2", "fact": "A."}, {"cite": "us-fed/119/s/3/sec-4", "fact": "B."}])
    assert "1. A. [cite:us-fed/119/hr/1/sec-2]\n2. B. [cite:us-fed/119/s/3/sec-4]" in seen["user"]


@needs_graph
def test_model_routing_failure_uses_rule_router(state, monkeypatch):
    class DownTasks:
        def route(self, *a):
            raise OllamaError("Ollama is not reachable")
    monkeypatch.setattr(llm_tasks, "Tasks", DownTasks)
    p = llm.OllamaProvider(state)
    assert p.route(ARB, "", A.REQUEST_TYPES)["codes"] == ["H05", "H06"]
