"""End to end, for every starter question (config/suggestions.yaml) and the five test questions:
over HTTP against a running server, and by clicking each starter card in a real browser, a
non-empty answer comes back and every sentence is cited to a provision the response resolves.
A bare "Summarize" must come back as one follow-up question with choices, never empty.

Uses the same server and browser fixtures as test_e2e_acceptance.py (E2E_URL / E2E_PASSWORD to run
against a running copy; E2E_LLM_PROVIDER=ollama to run the local server on the local model).
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

import pytest
import yaml

from tests.test_e2e_acceptance import ANSWER_TIMEOUT_MS, _page, base_url, browser, pytestmark  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
STARTERS = yaml.safe_load((ROOT / "config" / "suggestions.yaml").read_text(encoding="utf-8"))
TEST_QUESTIONS = ["Give me the landscape of data privacy", "Summarize federal AI bills on hiring",
                  "Which bills address AI in arbitration?", "What's happening with deepfakes?"]
TIMEOUT_S = ANSWER_TIMEOUT_MS // 1000


def _post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return r.status, json.loads(r.read())


needs_open_api = pytest.mark.skipif(bool(os.environ.get("E2E_PASSWORD")), reason="API check needs no password gate")


@needs_open_api
@pytest.mark.parametrize("question", sorted({s["message"] for s in STARTERS} | set(TEST_QUESTIONS)))
def test_api_answers_with_citations(base_url, question):  # noqa: F811
    status, r = _post(base_url, "/ask", {"question": question})
    assert status == 200
    sentences = r["answer"]["sentences"]
    assert r["answer"]["text"].strip() and sentences, f"empty answer for {question!r}: {r['answer']}"
    ids = {c["id"] for c in r["citations"]}
    for s in sentences:
        assert s["cites"], f"uncited sentence: {s['text']!r}"
        assert set(s["cites"]) <= ids, f"citation not resolved: {s['cites']}"
    assert all(c["chip"] and c["quote"] for c in r["citations"])
    # The UI's route: a cite with no citation record would render no source card.
    _, full = _post(base_url, "/api/ask", {"question": question})
    assert all(i in full["citations"] for s in full["sentences"] for i in s["cites"])


@needs_open_api
def test_api_bare_summarize_asks_with_choices(base_url):  # noqa: F811
    _, r = _post(base_url, "/ask", {"question": "Summarize"})
    assert r["answer"]["follow_up"] and r["answer"]["sentences"] == []
    _, full = _post(base_url, "/api/ask", {"question": "Summarize"})
    assert full["choices"][0]["code"] == "*" and len(full["choices"]) == 4


@pytest.mark.parametrize("starter", STARTERS, ids=[s["label"] for s in STARTERS])
def test_browser_starter_card_gives_cited_answer(browser, base_url, starter):  # noqa: F811
    page, errors = _page(browser, base_url, reduced_motion="reduce")
    page.locator("#starters button", has_text=starter["label"]).click()
    page.get_by_role("status").or_(page.locator(".ln-src")).first.wait_for(timeout=10000)  # status shows at once
    sources = page.locator(".ln-src")
    sources.first.wait_for(timeout=ANSWER_TIMEOUT_MS)
    step = page.locator('div[id^="step-"]', has=page.locator(".ln-findings")).last
    lede = step.locator(".ai-message .prose").first
    assert lede.text_content().strip() and lede.locator('a[href^="#src-"]').count() > 0  # cited opening paragraph
    assert step.locator("article.ln-bill").count() > 0  # bill cards
    marks = {int(a.get_attribute("href")[5:]) for a in step.locator('a[href^="#src-"]').all()}
    # Folded rows aren't built until opened (so long answers don't lag); the section lists them all.
    rows = {int(n) for n in step.locator(".ln-findings").first.get_attribute("data-rows").split()}
    assert marks <= rows and rows == set(range(1, len(rows) + 1))  # every marker points to a numbered row
    built = {int(x.get_attribute("data-n")) for x in step.locator(".ln-src").all()}
    if folded := sorted(marks - built):  # a marker whose row is folded away: clicking it opens the row
        step.locator(f'a[href="#src-{folded[0]}"]').first.click()
        step.locator(f'.ln-src[data-n="{folded[0]}"].open').wait_for(timeout=5000)
    assert errors == []


def test_browser_bare_summarize_offers_choices(browser, base_url):  # noqa: F811
    page, errors = _page(browser, base_url, reduced_motion="reduce")
    page.locator("#chat-input").click()
    page.keyboard.type("Summarize")
    page.keyboard.press("Enter")
    page.get_by_text("Summarize what?").wait_for(timeout=ANSWER_TIMEOUT_MS)
    page.get_by_role("button", name="Overall federal landscape").click()
    page.locator(".ln-tiles").wait_for(timeout=ANSWER_TIMEOUT_MS)
    assert errors == []
