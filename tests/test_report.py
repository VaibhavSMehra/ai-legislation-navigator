"""Chat step 6: the "Download report" Word file (app/report.py), built from an answer and its page
view on the codes-only public graph, then read back. No model is called."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import pytest
from docx import Document

from app import presentation, report, service

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
needs_graph = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
WHEN = datetime(2026, 11, 5, 14, 30, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    return service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")


def _read(data: bytes):
    doc = Document(io.BytesIO(data))
    text = "\n".join(p.text for p in doc.paragraphs)
    links = doc.part.rels.values()
    return doc, text, [r.target_ref for r in links if r.reltype.endswith("/hyperlink")]


def test_filename_is_safe_and_dated():
    assert report.filename("Compare California & Texas AI laws?", WHEN) == \
        "navigator-compare-california-texas-ai-laws-20261105-1430.docx"


@needs_graph
def test_report_has_the_answer_every_bill_and_its_cited_sections(state):
    r = service.ask(state, "Which bills address AI in arbitration?")
    view = presentation.build(state, r, 0.1)
    doc, text, links = _read(report.build(state, r, view, WHEN))
    assert "Which bills address AI in arbitration?" in text and "November 05, 2026" in text
    assert view["lede"][0]["text"] in text
    for c in view["cards"]:
        assert f"{c['bill']}: {c['title']}" in text
        for row in c["rows"]:
            assert f"[{row['n']}] {row['section']}" in text  # numbered as on the page
    assert any("congress.gov" in u for u in links)  # official links are clickable
    assert "not legal advice" in text


@needs_graph
def test_a_place_comparison_becomes_a_table(state):
    r = service.ask(state, "Which bills address AI in arbitration?")
    cite = next(iter(r["citations"]))
    r["places"] = {"subject": "arbitration", "columns": ["U.S. federal", "California"],
                   "rows": [{"label": "In force (law)",
                             "cells": [{"text": "1: H.R. 9715", "cites": [cite], "items": [{"text": "H.R. 9715", "cites": [cite]}]},
                                       {"text": "None loaded", "cites": []}]}]}
    view = presentation.build(state, r, 0.1)
    doc, _, _ = _read(report.build(state, r, view, WHEN))
    rows = [[c.text for c in row.cells] for row in doc.tables[0].rows]
    assert rows[0] == ["", "U.S. federal", "California"]
    assert rows[1][0] == "In force (law)" and rows[1][1].startswith("1: H.R. 9715 [") and rows[1][2] == "None loaded"
