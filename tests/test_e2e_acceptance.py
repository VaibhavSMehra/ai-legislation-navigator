"""End-to-end acceptance in a real browser (Playwright driving the installed Edge or Chrome),
against the Chainlit UI.

"Which federal bills address AI in arbitration or dispute resolution?" must show H.R. 9715
Sec. 2 under H05 in the Sources card, with an official link that opens the bill page, plus its
two readings, in that bill's card. (Federal stand-in for CA SB 574 until state bills are loaded.)

Locally the test starts the app itself on the codes-only public graph. Set E2E_URL to run it
against a running copy; the review step, which writes a decision, then runs only if
E2E_ALLOW_WRITE=1. E2E_LLM_PROVIDER=ollama runs the local server on the local model.
Requests to congress.gov are intercepted, so the test never hits a site that blocks bots.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "Which federal bills address AI in arbitration or dispute resolution?"
OFFICIAL = "https://www.congress.gov/bill/119th-congress/house-bill/9715"
ANSWER_TIMEOUT_MS = (330 if os.environ.get("E2E_LLM_PROVIDER") == "ollama" else 90) * 1000

playwright = pytest.importorskip("playwright.sync_api")
REMOTE = os.environ.get("E2E_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not REMOTE and not (ROOT / "tests" / "fixtures" / "graph.public.ttl.gz").exists(),
                                reason="public graph missing")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    if REMOTE:
        yield REMOTE
        return
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if k not in ("NO_UI", "APP_PASSWORD")}
    env.update(GRAPH_PATH=str(ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"), TOPIC_LABELS="off", HF_HUB_OFFLINE="1",
               LLM_PROVIDER=os.environ.get("E2E_LLM_PROVIDER", "none"), TORF=os.environ.get("E2E_TORF", "off"),
               DECISIONS_PATH=str(tmp_path_factory.mktemp("e2e") / "decisions.jsonl"))
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    import urllib.request
    for _ in range(240):
        try:
            urllib.request.urlopen(url + "/api/health", timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    else:
        proc.kill()
        pytest.fail("app did not start")
    yield url
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        for channel in ("msedge", "chrome", None):
            try:
                b = p.chromium.launch(channel=channel, headless=True) if channel else p.chromium.launch(headless=True)
                break
            except Exception:  # noqa: BLE001 - try the next installed browser
                continue
        else:
            pytest.skip("no Chromium-based browser available")
        yield b
        b.close()


def _page(browser, base_url, **kw):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, **kw)
    ctx.route("https://www.congress.gov/**", lambda route: route.fulfill(status=200, body="<title>stub</title>official"))
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    if os.environ.get("E2E_PASSWORD"):
        page.goto(base_url + "/login")
        page.fill("#pw", os.environ["E2E_PASSWORD"])
        page.click("button[type=submit]")
    with page.expect_websocket(timeout=60000) as ws:  # typed messages are dropped until the session connects
        page.goto(base_url + "/")
    ws.value.wait_for_event("framereceived", timeout=60000)
    page.locator("#chat-input").wait_for(timeout=60000)
    return page, errors


def ask(page, question: str) -> None:
    page.locator("#chat-input").click()
    page.keyboard.type(question)
    page.keyboard.press("Enter")


def test_acceptance_question_cites_h05_bill_with_official_link_and_readings(browser, base_url):
    page, errors = _page(browser, base_url)
    ask(page, QUESTION)
    bill = page.locator('article[data-bill="us-fed/119/hr/9715"]').first
    bill.wait_for(timeout=ANSWER_TIMEOUT_MS)
    assert "Intelligent Arbitration Act of 2026" in bill.text_content()
    card = bill.locator(".ln-src", has_text="Sec. 2").first
    assert "H05" in card.text_content()

    card.locator("button.ln-src-btn").click()  # the section row expands into the source
    link = card.get_by_role("link", name="Open official text")
    link.wait_for()
    assert link.get_attribute("href").startswith(OFFICIAL + "/text#:~:text=")
    assert link.get_attribute("target") == "_blank" and "noopener" in link.get_attribute("rel")
    with page.expect_popup() as popup:
        link.click()
    assert popup.value.url.startswith(OFFICIAL)
    popup.value.close()

    text = card.text_content()
    assert "Reading A" in text and "Reading B" in text and text.count("placeholder - not TORF") == 2
    assert page.get_by_text("Prototype.").count() == 1  # the banner
    assert errors == []


def test_citation_marker_opens_its_source(browser, base_url):
    page, errors = _page(browser, base_url, reduced_motion="reduce")
    ask(page, QUESTION)
    page.locator(".ln-src").first.wait_for(timeout=ANSWER_TIMEOUT_MS)
    page.locator('a[href="#src-2"]').first.click()
    page.locator('.ln-src.open[data-n="2"]').wait_for(timeout=5000)
    assert errors == []


def test_states_question_says_only_federal_is_loaded(browser, base_url):
    page, errors = _page(browser, base_url, reduced_motion="reduce")
    ask(page, "Which states restrict AI in arbitral decision-making?")
    page.get_by_text("Only U.S. federal bills are loaded so far").first.wait_for(timeout=ANSWER_TIMEOUT_MS)
    assert errors == []


@pytest.mark.skipif(bool(REMOTE) and os.environ.get("E2E_ALLOW_WRITE") != "1", reason="writes a decision")
def test_review_decision_leaves_queue_with_toast(browser, base_url):
    page, errors = _page(browser, base_url)
    page.locator("#chat-profiles").click()
    page.get_by_role("option", name="Interpretation Notes").click()
    queue = page.get_by_label("Interpretation Notes")
    queue.wait_for(timeout=30000)
    queue.get_by_role("radio", name="Reading A").first.click()
    queue.get_by_label("Rationale").first.fill("Subsection (a)(1) lists research-type uses; (a)(2) reads with them.")
    queue.get_by_role("button", name="Save decision").first.click()
    page.get_by_text("Decision saved to the graph").wait_for(timeout=30000)
    page.get_by_text("Nothing waiting for review.").wait_for(timeout=30000)
    assert errors == []
