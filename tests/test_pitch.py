"""Chat step 4: one-line pitches per bill (navigator/slice/pitch.py): the checks a model pitch must
pass, the file the backfill writes, and the pitch on the bill card. No model is called."""

from __future__ import annotations

from pathlib import Path

import pytest
from app import presentation, service
from navigator.slice import pitch as P

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
BILL = {"id": "us-fed/119/hr/1", "bill": "H.R. 1", "title": "AI Act",
        "sections": [{"id": "us-fed/119/hr/1/sec-2", "label": "Sec. 2", "heading": "Disclosure",
                      "text": "A provider shall disclose within 30 days that an AI system was used."},
                     {"id": "us-fed/119/hr/1/sec-3", "label": "Sec. 3", "heading": "Enforcement", "text": "The FTC enforces."}]}
GOOD = "Requires AI providers to tell people within 30 days when an AI system was used."


def test_a_good_pitch_is_kept_with_its_sections():
    src = P.prompt(BILL)
    out = P.check(BILL, {"pitch": GOOD.rstrip("."), "sections": ["[Sec. 2] Disclosure", "Section 3"]}, src)
    assert out == {"pitch": GOOD, "provisions": ["us-fed/119/hr/1/sec-2", "us-fed/119/hr/1/sec-3"]}


@pytest.mark.parametrize("data", [
    {"pitch": GOOD, "sections": ["Sec. 9"]},                                   # names no given section
    {"pitch": GOOD.replace("30", "90"), "sections": ["Sec. 2"]},               # a number the text doesn't state
    {"pitch": "Regulates AI.", "sections": ["Sec. 2"]},                        # too short
    {"pitch": GOOD + " It also sets fines for providers.", "sections": ["Sec. 2"]},  # two sentences
    {"pitch": "", "sections": ["Sec. 2"]}, None,
], ids=["no-section", "invented-number", "too-short", "two-sentences", "empty", "no-answer"])
def test_a_pitch_failing_a_check_is_dropped(data):
    assert P.check(BILL, data, P.prompt(BILL)) is None


def test_saved_pitches_load_and_dropped_ones_are_left_out(tmp_path):
    path = tmp_path / "pitches.json"
    P.save(path, {"a": {"pitch": GOOD, "provisions": ["a/sec-1"]}, "b": {"pitch": "", "provisions": []}}, {"model": "m"})
    assert set(P.load(path)) == {"a"}
    assert P.load(tmp_path / "missing.json") == {}


@needs_graph
def test_the_card_leads_with_the_pitch_citing_its_sections(tmp_path, monkeypatch):
    path = tmp_path / "pitches.json"
    P.save(path, {"us-fed/119/hr/9715": {"pitch": "Sets rules for using AI in arbitration.",
                                          "provisions": ["us-fed/119/hr/9715/sec-2", "us-fed/119/hr/9715/sec-99"],
                                          "model": "qwen3:8b"}}, {})
    monkeypatch.setenv("PITCHES_PATH", str(path))
    state = service.load(PUBLIC, decisions=tmp_path / "decisions.jsonl")
    r = service.ask(state, "Summarize H.R. 9715")
    card = presentation.build(state, r, 0.1)["cards"][0]
    assert card["pitch"]["text"] == "Sets rules for using AI in arbitration."
    assert card["pitch"]["cites"] == ["us-fed/119/hr/9715/sec-2"]  # a section the graph no longer has is dropped
    assert set(card["pitch"]["marks"]) <= {row["n"] for row in card["rows"]}


STATE = {"id": "us-tx/2025-2026/hb/1", "bill": "TX HB 1", "title": "AI Act",
         "sections": [{"id": "us-tx/2025-2026/hb/1/sec-1", "label": "SECTION 1.", "heading": "",
                       "text": "Subtitle A is amended by adding Chapter 616. Sec. 616.001. DEFINITIONS. In this chapter ..."},
                      {"id": "us-tx/2025-2026/hb/1/sec-2", "label": "SECTION 2.", "heading": "",
                       "text": "Section 13–321 of the Commercial Law Article is amended ..."}]}


@pytest.mark.parametrize("name,want", [
    ("[SECTION 1.] Definitions", "us-tx/2025-2026/hb/1/sec-1"),
    ("Section 2(a)", "us-tx/2025-2026/hb/1/sec-2"),
    ("Sec. 616.001", "us-tx/2025-2026/hb/1/sec-1"),      # the code section the bill section adds
    ("13-321", "us-tx/2025-2026/hb/1/sec-2"),            # written with a hyphen, an en dash in the text
    ("Sec. 9", None), ("Sec. 616.009", None), ("Definitions", None),
])
def test_the_section_a_pitch_names_is_found(name, want):
    assert P.section_named(STATE, name) == want


def test_abbreviations_are_not_sentence_breaks():
    text = "Requires U.S. Customs and Border Protection to use AI to screen cargo at ports of entry."
    out = P.check({**BILL, "sections": [{**BILL["sections"][0], "text": BILL["sections"][0]["text"] + " cargo"}]},
                  {"pitch": text, "sections": ["Sec. 2"]}, "")
    assert out and out["pitch"] == text
