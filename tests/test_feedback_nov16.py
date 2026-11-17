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


# Step 3: role views ----------------------------------------------------------------------------

ROLES_CFG = yaml.safe_load((ROOT / "config" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
ROLE_LINES = {
    "aaa": "What the bill means for AAA's services, operations and policy positions.",
    "arbitrator": "Effects on arbitration and other out-of-court proceedings, such as disclosure, AI in "
                  "decision-making, and evidence.",
    "lawyer": "Compliance duties, liability, litigation and courtroom effects.",
    "aide": "Effects on legal services organizations and the people they serve.",
}


def test_roles_config_has_the_four_roles_in_order_with_their_lines():
    assert list(ROLES_CFG) == ["aaa", "arbitrator", "lawyer", "aide"]
    assert [r["label"] for r in ROLES_CFG.values()] == ["AAA staff", "Arbitrator", "Lawyer", "Legal aid"]
    for k, line in ROLE_LINES.items():
        assert " ".join(ROLES_CFG[k]["description"].split()) == line
        assert ROLES_CFG[k]["angle"].strip()
    raw = (ROOT / "config" / "roles.yaml").read_text(encoding="utf-8")
    assert re.search(r"aide:.*\n(?:.*\n)*?\s*# TODO: confirm the meaning with Jennifer", raw)  # Legal aid is marked TODO


def test_meta_serves_roles_and_the_toggle_shows_the_line(client):
    roles = client.get("/api/meta").json()["roles"]
    assert [r["id"] for r in roles] == ["aaa", "arbitrator", "lawyer", "aide"]
    assert {r["id"]: r["description"] for r in roles} == ROLE_LINES
    html = (ROOT / "app" / "web" / "navigator.html").read_text(encoding="utf-8")
    assert '<p class="viewing-desc" id="profile-desc"></p>' in html and 'aria-describedby="profile-desc"' in html
    assert 'load("profile", "aaa")' in JS  # AAA staff is the default; nothing asks the reader to choose
    assert 'role: load("profile", "aaa")' in JS  # Ask sends the role with the question


def test_each_role_gets_its_own_angle_and_the_same_rules():
    from app import narrator
    systems = {r: narrator.role_system(r) for r in ROLES_CFG}
    assert len(set(systems.values())) == 4
    for r, s in systems.items():
        assert s.startswith(narrator.SYSTEM)  # every rule still applies: only facts, cited, no verdicts
        assert " ".join(ROLES_CFG[r]["angle"].split())[:60] in " ".join(s.split())
        assert "State only what the facts say" in s and "never infer an effect" in s
    assert narrator.role_system(None) == narrator.SYSTEM and narrator.role_system("nobody") == narrator.SYSTEM


def test_ask_carries_the_role_and_ignores_an_unknown_one(client):
    r = client.post("/api/ask", json={"question": "Explain H.R. 9715 in plain English", "role": "arbitrator"}).json()
    assert r["role"] == "arbitrator"
    assert client.post("/api/ask", json={"question": "Explain H.R. 9715 in plain English", "role": "x"}).json()["role"] is None
    assert client.post("/api/ask", json={"question": "Explain H.R. 9715 in plain English"}).json()["role"] is None


def test_role_reaches_the_model_prompt_only_for_a_bill_question(monkeypatch):
    """Decision 2026-11-17 (option A): the role shapes a one-bill answer only. Every other answer
    gets the prompt and checks it had before roles (role=None), so it stays on the tested path."""
    from app import llm, narrator
    seen = []

    class Fake:
        def write(self, question, facts, role=None):
            seen.append(role)
            return []

    monkeypatch.setattr(narrator, "narrator", lambda: Fake())
    p = llm.ConversationalProvider(state=None, profile="legal", role="lawyer")
    fact = [{"cite": "x", "fact": "f", "kind": "place"}]
    p.narrate("Which states regulate deepfakes?", fact)  # a general question
    p.narrate("Tell me about CA SB 53", fact, as_reader=True)  # answer._bill_summary
    assert seen == [None, "lawyer"]
    src = (ROOT / "src" / "navigator" / "slice" / "answer.py").read_text(encoding="utf-8")
    assert src.count("as_reader=True") == 1  # only the one-bill path asks as the reader
    assert narrator.role_system(None) == narrator.SYSTEM and "Reader:" not in narrator.user_prompt("q", fact, None)


def test_role_answers_drop_invented_names_and_commentary():
    """With a reader's angle the model reaches for names and "what this means for you" lines; code
    drops any sentence naming a body its facts don't name, or commenting on the reader."""
    from app.narrator import names_grounded, no_commentary
    sec = "added to Division 8 of the Business and Professions Code; the Government Operations Agency"
    assert not names_grounded("It is enforced by the Business and Professions Commission. [cite:x]", sec)
    assert names_grounded("It sits within the Government Operations Agency. [cite:x]", sec)
    facts = "parties must consent to the use of ai by an arbitrator"
    assert not no_commentary("It requires consent, which affects AAA's services. [cite:x]", facts)
    assert not no_commentary("The bill does not establish a private right of action. [cite:x]", facts)
    assert not no_commentary("It protects legal aid clients. [cite:x]", facts)
    assert no_commentary("Parties must consent before an arbitrator uses AI. [cite:x]", facts)


def test_roles_order_a_bills_facts_by_their_own_labels():
    """Each role's lead codes are real taxonomy codes, so ordering uses existing labels only."""
    codes = set(re.findall(r"^\s*-?\s*code:\s*([A-K]\d\d)", (ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"), re.M))
    effects = {"restrictive", "obligative", "generative", "constraintive", "extinctive", "amendatory", "clarificative", "non_binding"}
    for r in ROLES_CFG.values():
        assert set(r["lead_codes"]) <= codes or not codes
        assert set(r["lead_effects"]) <= effects
    assert len({tuple(r["lead_codes"]) + tuple(r["lead_effects"]) for r in ROLES_CFG.values()}) == 4


def test_aaa_staff_keeps_the_fast_stored_bill_summary():
    """Decision 2026-11-16 (option b): AAA staff, the default reader, sees the bill's stored summary;
    the other three get it written live for them."""
    from app import llm
    assert {r: c["bill_answer"] for r, c in ROLES_CFG.items()} == {
        "aaa": "stored", "arbitrator": "model", "lawyer": "model", "aide": "model"}
    assert not llm.ConversationalProvider(None, "legal", role="aaa").role_bill_model
    assert llm.ConversationalProvider(None, "legal", role="lawyer").role_bill_model


# Step 4: name the main user --------------------------------------------------------------------

AUDIENCE = "Built for AAA staff tracking AI legislation. Others can use it as a reference."


def test_audience_line_on_home_and_data_screens(client):
    assert UI_TEXT["audience"] == AUDIENCE
    assert client.get("/api/meta").json()["ui_text"]["audience"] == AUDIENCE
    assert "<h1>What's Changed</h1>\n          <p class=\"audience\">${esc(uiText(\"audience\"))}</p>" in JS  # home page
    assert '<h1>Data</h1><p class="audience">${esc(uiText("audience"))}</p>' in JS  # the about-the-data screen


def test_no_login_or_access_change():
    """Step 4 is wording only: the sign-in code and its routes are as before this branch."""
    import subprocess
    if subprocess.run(["git", "rev-parse", "--verify", "-q", "screens"], cwd=ROOT, capture_output=True).returncode:
        pytest.skip("needs the screens branch to compare against")
    changed = subprocess.run(["git", "diff", "--name-only", "screens", "--", "app/auth.py"], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
    assert changed == ""
    main_src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert main_src.count("auth.") == subprocess.run(
        ["git", "show", "screens:app/main.py"], cwd=ROOT, capture_output=True, text=True).stdout.count("auth.")
