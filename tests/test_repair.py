"""Mojibake: the decoder reads the declared charset (else UTF-8), and stored records are repaired in
place with every offset moved. The data checks (records, exported graph) run where the local data is."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from navigator.pipeline import repair as R
from navigator.pipeline.sources import legiscan as L
from navigator.pipeline.sources.base import sha256

ROOT = Path(__file__).resolve().parents[1]
# UTF-8 read as Latin-1 ("â\x80\x99"), or as Windows-1252 ("â€™"): a lead byte and its continuations.
MOJIBAKE = re.compile("[Â-ß][\u0080-¿]|[à-ï][\u0080-¿]{2}|â€|Â(?=\\s|$)")  # the last: an NBSP whose NBSP became a space


@pytest.mark.parametrize("bad,good", [
    ("Public Employeesâ\u0080\u0099 Retirement", "Public Employees’ Retirement"),  # Latin-1
    ("When the â€œHealthâ€\u009d Act", "When the “Health” Act"),  # Windows-1252
    ("provisions of Â§ 2.2-1509", "provisions of § 2.2-1509"),
    ("Province of QuÃ©bec", "Province of Québec"),
    ("(b)Â (1)Â An arbitrator", "(b) (1) An arbitrator"),  # an NBSP whose NBSP was already a space
    ("ends with aÂ", "ends with a"),
    ("an NBSP:Â here", "an NBSP: here"),
])
def test_the_wrong_decode_is_reversed(bad, good):
    assert R.fix_text(bad)[0] == good


def test_correct_text_is_left_alone():
    t = "Québec — naïve “quoted” § 5, café menu, 50°"
    assert R.fix_text(t) == (t, [])


def test_a_record_is_repaired_with_its_offsets_moved():
    bad = "SEC. 1. The Employeesâ\u0080\u0099 plan â\u0080\u0094 uses artificial intelligence."
    i = bad.index("artificial intelligence")
    sec = {"text": bad, "text_sha256": sha256(bad), "chars": len(bad), "label": "Sec. 1", "heading": "",
           "ai_spans": [[i, i + 23, "artificial intelligence"]], "ai_terms": [{"term": "artificial intelligence",
           "start": i, "end": i + 23}], "sentences": [{"start": 0, "end": len(bad), "legal_effect": []}],
           "labels": [{"code": "X01", "quote_start": i, "quote_end": i + 23, "evidence_quote": "artificial intelligence"}],
           "extraction": {"text": bad, "actors": [{"name": "Employeesâ\u0080\u0099 plan", "start": 13, "end": 31}]}}
    rec = {"id": "us-ca/x", "jurisdiction": "US-CA", "title": "Employeesâ\u0080\u0099 plan", "sections": [sec]}
    assert R.repair_record(rec) == 1
    s = rec["sections"][0]
    assert s["text"] == "SEC. 1. The Employees’ plan — uses artificial intelligence."
    start, end, _ = s["ai_spans"][0]
    assert s["text"][start:end] == "artificial intelligence"
    assert s["text"][s["ai_terms"][0]["start"]:s["ai_terms"][0]["end"]] == "artificial intelligence"
    assert s["text"][s["labels"][0]["quote_start"]:s["labels"][0]["quote_end"]] == "artificial intelligence"
    assert s["sentences"][0]["end"] == len(s["text"]) and s["extraction"]["text"] == s["text"]
    assert s["text_sha256"] == sha256(s["text"]) and s["chars"] == len(s["text"])
    assert rec["title"] == "Employees’ plan" and R.repair_record(rec) == 0  # idempotent


@pytest.mark.parametrize("raw,expected", [
    ("<html><head><meta charset='windows-1252'></head><p>Employees’</p></html>".encode("cp1252"), "Employees’"),
    ('<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1"><p>Québec</p>'.encode("latin-1"),
     "Québec"),
    (b"\xef\xbb\xbf<p>Employees\xe2\x80\x99</p>", "Employees’"),  # BOM
    ("<p>Employees’ — § 5</p>".encode("utf-8"), "Employees’ — § 5"),  # undeclared: UTF-8
])
def test_html_is_decoded_with_its_declared_charset_else_utf8(raw, expected):
    assert expected in L.html_text(raw)


RECORDS = ROOT / "data" / "pipeline" / "records"
GRAPH = ROOT / "data" / "graph.ttl"


@pytest.mark.skipif(not RECORDS.exists(), reason="no stored records")
def test_no_stored_record_has_mojibake():
    bad = [p.stem for p in RECORDS.glob("*.json") if MOJIBAKE.search(p.read_text(encoding="utf-8"))]
    assert not bad, f"{len(bad)} records, e.g. {bad[:5]}"


@pytest.mark.skipif(not GRAPH.exists(), reason="no exported graph")
def test_no_graph_literal_has_mojibake():
    text = GRAPH.read_text(encoding="utf-8")
    hits = [text[max(0, m.start() - 20):m.end() + 5] for m in MOJIBAKE.finditer(text)]
    assert not hits, f"{len(hits)} hits, e.g. {[json.dumps(h) for h in hits[:3]]}"
