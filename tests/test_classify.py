"""Tests for classification helpers (no model calls, no confidential taxonomy)."""

from __future__ import annotations

import pytest

from navigator.llm import classify as C
from navigator.llm.ollama_client import OllamaClient, OllamaError

CLUSTERS = [{"code": "A", "title": "Governance", "description": "d"}, {"code": "B", "title": "Work", "description": "d"}]


def test_short_sections_are_kept_whole_and_long_ones_keep_ai_windows():
    assert C.trim_section("short text", [], 100, 10) == "short text"
    text = "x" * 500 + " artificial intelligence " + "y" * 500
    s = text.index("artificial")
    out = C.trim_section(text, [(s, s + 23, "artificial intelligence")], 120, 40)
    assert "artificial intelligence" in out and len(out) <= 130 and out.startswith("…")


def test_quote_ok_normalizes_whitespace_and_punctuation_but_rejects_paraphrase():
    text = "The Secretary shall—\n (1) establish a program on artificial intelligence’s risks."
    assert C.quote_ok("establish a program on artificial intelligence's risks", text)
    assert C.quote_ok("The Secretary shall- (1) establish", text)
    assert not C.quote_ok("establish a new program on AI risks", text)
    assert not C.quote_ok("the", text)  # too short to be evidence


def test_stage1_checks():
    codes = {"A", "B"}
    assert C.check_stage1(None, codes, 3) == ["invalid JSON"]
    assert C.check_stage1({"qualifies": True, "clusters": ["A"], "reason": "r"}, codes, 3) == []
    assert "qualifies with no cluster" in C.check_stage1({"qualifies": True, "clusters": [], "reason": ""}, codes, 3)
    assert C.check_stage1({"qualifies": True, "clusters": ["Z"], "reason": ""}, codes, 3)


def test_prompts_constrain_codes():
    ctx = {"bill_title": "t", "label": "Sec. 1", "heading": "h", "definitions": "", "text": "body"}
    _, s1 = C.stage1_prompt(ctx, CLUSTERS, 3)
    assert s1["properties"]["main_cluster"]["enum"] == ["A", "B"]
    assert s1["properties"]["extra_clusters"]["maxItems"] == 2  # main + 2 extra = 3-cluster cap
    answer = {"qualifies": True, "reason": "r", "main_cluster": "B", "main_quote": "q",
              "extra_clusters": [{"code": "A", "quote": "q2"}]}
    assert [c["code"] for c in C.stage1_clusters(answer)] == ["B", "A"]
    assert C.check_stage1(answer, {"A", "B"}, 3) == []
    topics = [{"code": "A01", "title": "t", "definition": "d", "includes": "i", "boundary": "b"}]
    _, s2 = C.stage2_prompt(ctx, CLUSTERS[0], topics, {"code": "A99", "title": "Other"}, [])
    assert s2["properties"]["labels"]["items"]["properties"]["code"]["enum"] == ["A01", "A99"]


def test_watchlist_by_related_family():
    watch = [{"code": "W01", "related": ["C", "G", "B02"]}, {"code": "W03", "related": ["A", "F"]}]
    assert [w["code"] for w in C.watch_for_cluster(watch, "B")] == ["W01"]
    assert [w["code"] for w in C.watch_for_cluster(watch, "A")] == ["W03"]


def test_cloud_models_are_refused():
    with pytest.raises(OllamaError):
        OllamaClient({"base_url": "http://localhost:11434", "model": "gpt-oss:120b-cloud"}, ["cloud"])
