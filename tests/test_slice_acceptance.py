"""Acceptance test for the vertical slice (end to end with the local model).

"Which federal bills address AI in arbitration or dispute resolution?" must return the
arbitration bill from step 0a (H.R. 9715) under H05 (or H06), cited to the exact section, with
two competing readings because it is marked onBoundary. Needs Ollama running and the readings
batch (scripts/slice_llm.py readings); skipped otherwise.
"""

from __future__ import annotations

import pytest
import requests

from navigator.slice import answer as A
from navigator.slice import context

ROOT = context.ROOT
QUESTION = "Which federal bills address AI in arbitration or dispute resolution?"
SECTION = "us-fed/119/hr/9715/sec-2"


def _ollama_up() -> bool:
    try:
        return requests.get("http://localhost:11434/api/version", timeout=3).ok
    except requests.RequestException:
        return False


pytestmark = [
    pytest.mark.skipif(not (ROOT / "data" / "bills").exists() or not (ROOT / "ontology" / "aaa_codes.ttl").exists(),
                       reason="slice data not generated"),
    pytest.mark.skipif(not context.PATHS["readings"].exists(), reason="readings batch not run"),
    pytest.mark.skipif(not _ollama_up(), reason="Ollama is not running"),
]


@pytest.fixture(scope="module")
def answer():
    from navigator.slice.llm_tasks import Tasks
    ctx = context.load({"decisions": ROOT / "data" / "review" / "__none__.ttl"})  # no reviewer decisions
    return ctx, A.ask(QUESTION, ctx, Tasks())


def test_returns_the_arbitration_bill_under_h05_or_h06(answer):
    _, ans = answer
    assert SECTION in ans.citations, (ans.route, list(ans.citations))
    fact = ans.citations[SECTION]["fact"]
    assert "H05" in fact or "H06" in fact


def test_citation_points_at_the_exact_section_text(answer):
    ctx, ans = answer
    c = ans.citations[SECTION]
    text = next(s["text"] for b in ctx.bills for s in b["sections"] if s["id"] == SECTION)
    assert text[c["start"]:c["end"]] == c["quote"]
    assert c["url"].startswith("https://www.govinfo.gov/") and "9715" in c["url"]


def test_every_sentence_is_cited(answer):
    _, ans = answer
    assert ans.sentences and all(A.CITE.search(s) for s in ans.sentences)


def test_on_boundary_section_has_two_readings(answer):
    _, ans = answer
    if ans.citations[SECTION]["on_boundary"]:
        rs = ans.readings[SECTION]
        assert [r["label"] for r in rs] == ["A", "B"] and all(r["text"] for r in rs)
        assert all(r["note"] == "placeholder - not TORF" for r in rs)
