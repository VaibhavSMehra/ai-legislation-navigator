"""AAA's Nov 16 check-in fixes: labels, explanations and prompts only (no classification,
filter or unit-rule changes). One section per step."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
JS = (ROOT / "app" / "web" / "navigator.js").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "web" / "navigator.css").read_text(encoding="utf-8")
UI_TEXT = yaml.safe_load((ROOT / "config" / "ui_text.yaml").read_text(encoding="utf-8"))

STANCE_HELP = ("This scale shows a section's stance toward AI. Generative = permits or encourages AI use. "
               "Restrictive = limits or constrains AI use. Some sections are both.")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    if not PUBLIC.exists():
        pytest.skip("public graph not built")
    from fastapi.testclient import TestClient

    from app import main, service
    main._state = service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_password(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)


# Step 1: explain the color scale ---------------------------------------------------------------

def test_stance_wording_lives_in_one_config_string():
    assert UI_TEXT["stance_scale_help"] == STANCE_HELP
    assert "Generative = permits" not in JS  # the page reads it from config, never hard-codes it


def test_meta_serves_the_stance_wording(client):
    assert client.get("/api/meta").json()["ui_text"]["stance_scale_help"] == STANCE_HELP


def test_every_color_scale_gets_the_tooltip():
    # bill view legend, landscape donut, compare tonal-zone row
    assert "Stance toward AI ${stanceTip()}" in JS
    assert "<h4>Restrictive, enabling or both ${stanceTip()}</h4>" in JS
    assert '["Tonal zones (preliminary)", stanceTip()]' in JS
    assert 'role="tooltip"' in JS and "aria-describedby" in JS
    assert ".info:focus-within .info-tip" in CSS  # keyboard users see it too, not only hover


def test_color_bands_are_named_in_words():
    for name in ("Strongly generative", "Mildly generative", "Neutral", "Mildly restrictive", "Strongly restrictive"):
        assert f'"{name}"' in JS
    assert re.search(r'class="zonetag">\$\{esc\(p\.zone \|\| "Not scored"\)\}', JS)  # each provision says its band
    assert 'title="${esc(s.zone || "Not scored")}"' in JS  # each sentence band in the strip
    assert all(label in JS for label in ('"Restrictive only"', '"Enabling only"', 'label: "Both"'))


# Step 2: Review queue -> Interpretation Notes --------------------------------------------------

NOTES_INTRO = ("Flag an ambiguous section, choose a reading, and explain why. Notes show the name you enter, "
               "if any, and never change the tool's answers.")
SEC2 = "us-fed/119/hr/9715/sec-2"  # the fixture's section with competing readings
ASKS = ["Which federal bills address AI in arbitration or dispute resolution?",  # cites SEC2 with its readings
        "Explain H.R. 9715 in plain English", "Which bills address deepfakes?"]
# The code that builds an answer: what is asked, what is looked up, what the model is given, what is shown.
ANSWER_CODE = ["src/navigator/slice/answer.py", "src/navigator/slice/queries.py", "app/narrator.py",
               "app/planner.py", "app/llm.py", "app/presentation.py", "app/report.py", "app/router.py"]


def test_visible_label_is_interpretation_notes_everywhere():
    assert '{ id: "review", label: "Interpretation Notes" }' in JS  # the route stays "review"
    visible = [line for line in JS.splitlines() if not line.strip().startswith("//")]
    assert not [line for line in visible if re.search(r"review queue", line, re.I)]
    chat = (ROOT / "app" / "chainlit_app.py").read_text(encoding="utf-8")
    assert 'ChatProfile(name="Interpretation Notes"' in chat and "**Review queue**" not in chat
    assert 'aria-label="Interpretation Notes"' in (ROOT / "public" / "elements" / "ReviewQueue.jsx").read_text(encoding="utf-8")


def test_notes_intro_line_is_in_config_and_on_the_screen(client):
    assert UI_TEXT["notes_intro"] == NOTES_INTRO
    assert client.get("/api/meta").json()["ui_text"]["notes_intro"] == NOTES_INTRO
    assert '<h1>Interpretation Notes</h1>\n          <p class="notes-intro">${esc(uiText("notes_intro"))}</p>' in JS


def test_answer_code_never_reads_notes():
    for path in ANSWER_CODE:
        src = (ROOT / path).read_text(encoding="utf-8")
        for name in ("ReviewDecision", "selectedBy", "chosenReading", "decidedItem", "decisions_path", "decided_items"):
            assert name not in src, f"{path} reads {name}"


def test_recording_notes_changes_no_answer_and_no_classification(tmp_path):
    """Ask, record a note on every open case, ask again: every answer is identical (bar its one-off
    report key), and the graph only gains the notes' own records; no label, topic or reading changes."""
    if not PUBLIC.exists():
        pytest.skip("public graph not built")
    from fastapi.testclient import TestClient
    from rdflib import RDF

    from app import main, service
    from navigator.slice.ontology import NAV
    main._state = service.load(PUBLIC, decisions=tmp_path / "decisions.jsonl")
    g = main._state.graph

    def answers(c):
        out = []
        for q in ASKS:
            r = c.post("/api/ask", json={"question": q}).json()
            r.pop("report_key", None)
            out.append(r)
        return out

    with TestClient(main.app) as c:
        before, triples = answers(c), set(g)
        assert before[0]["readings"][SEC2]  # the noted section's readings are in the answer
        cases = c.get("/api/review/cases").json()["cases"]
        assert cases
        for case in cases:
            r = c.post(f"/api/review/{case['id']}", json={"choice": "A", "rationale": "Reading A fits (a)(2).",
                                                         "cited": [SEC2], "reviewer": "test"})
            assert r.status_code == 200
        assert c.get("/api/review/decisions").json()["decisions"]
        after = answers(c)
    assert after == before
    assert after[0]["readings"][SEC2] == before[0]["readings"][SEC2]  # both readings still shown; none preselected
    added, removed = set(g) - triples, triples - set(g)
    assert not removed
    notes = set(g.subjects(RDF.type, NAV.ReviewDecision))
    assert notes and all(s in notes or p == NAV.selectedBy for s, p, _ in added)
