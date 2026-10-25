"""End-to-end acceptance in a real browser (Playwright driving the installed Edge or Chrome).

"Which federal bills address AI in arbitration or dispute resolution?" must show H.R. 9715
Sec. 2 under H05 with a citation chip whose link opens the official bill page, plus its two
readings. (Federal stand-in for CA SB 574 until state bills are loaded.)

Locally the test starts the app itself on the codes-only public graph. Set E2E_URL to run it
against a deployed copy (and E2E_PASSWORD if the password gate is on); the review step,
which writes a decision, then runs only if E2E_ALLOW_WRITE=1.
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

playwright = pytest.importorskip("playwright.sync_api")
REMOTE = os.environ.get("E2E_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(
    not REMOTE and not ((ROOT / "frontend" / "dist" / "index.html").exists() and (ROOT / "data" / "graph.public.ttl.gz").exists()),
    reason="frontend not built or public graph missing")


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
    env = {**os.environ, "GRAPH_PATH": str(ROOT / "data" / "graph.public.ttl.gz"), "LLM_PROVIDER": "none",
           "DECISIONS_PATH": str(tmp_path_factory.mktemp("e2e") / "decisions.jsonl"), "APP_PASSWORD": ""}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    import urllib.request
    for _ in range(120):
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
    page.goto(base_url + "/")
    return page, errors


def test_acceptance_question_cites_h05_bill_with_official_link_and_readings(browser, base_url):
    page, errors = _page(browser, base_url)
    page.fill("#q", QUESTION)
    page.keyboard.press("Enter")
    card = page.locator("li", has_text="H.R. 9715 · Sec. 2").first
    card.wait_for(timeout=30000)
    assert "H05" in card.text_content()

    chip = card.get_by_role("button", name="US H.R. 9715 · Sec. 2")
    chip.focus()  # keyboard focus opens the popover too
    link = card.get_by_role("link", name="Open official text")
    link.wait_for()
    assert link.get_attribute("href").startswith(OFFICIAL + "/text#:~:text=")
    assert link.get_attribute("target") == "_blank" and "noopener" in link.get_attribute("rel")
    with page.expect_popup() as popup:
        link.click()
    assert popup.value.url.startswith(OFFICIAL)
    popup.value.close()

    page.keyboard.press("Escape")
    card.get_by_role("button", name="Boundary").click()
    readings = card.locator("text=Reading A").or_(card.locator("text=Reading B"))
    readings.first.wait_for()
    text = card.text_content()
    assert "Reading A" in text and "Reading B" in text and text.count("placeholder - not TORF") == 2
    assert errors == []


def test_states_question_says_only_federal_is_loaded(browser, base_url):
    page, errors = _page(browser, base_url, reduced_motion="reduce")
    page.fill("#q", "Which states restrict AI in arbitral decision-making?")
    page.keyboard.press("Enter")
    page.get_by_text("Only U.S. federal bills are loaded so far").wait_for(timeout=30000)
    assert errors == []


@pytest.mark.skipif(bool(REMOTE) and os.environ.get("E2E_ALLOW_WRITE") != "1", reason="writes a decision")
def test_review_decision_leaves_queue_with_toast(browser, base_url):
    page, errors = _page(browser, base_url)
    page.goto(base_url + "/#/review")
    page.get_by_role("heading", name="Review queue").wait_for()
    if page.evaluate("fetch('/api/meta').then(r => r.json()).then(m => m.decisions_reset_on_restart)"):
        page.get_by_text("Demo: review decisions reset on restart.").wait_for()
    page.locator("label", has_text="Reading A").first.click()
    page.get_by_label("Rationale").fill("Subsection (a)(1) lists research-type uses; (a)(2) reads with them.")
    page.get_by_role("button", name="Save decision").click()
    page.get_by_role("status").filter(has_text="Decision saved to the graph").wait_for()
    page.get_by_text("Nothing waiting for review.").wait_for()
    assert errors == []
