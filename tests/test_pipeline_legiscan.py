"""Pipeline step 3: the LegiScan connection (recorded responses; no live calls, no ingestion).

Fixtures: tests/fixtures/pipeline/legiscan.json, recorded by
`python scripts/record_pipeline_fixtures.py legiscan --state CA --bill AB1018` (key stripped;
search results and the master list trimmed to AB 1018 and two other candidates).
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import pytest

from navigator.pipeline.replay import ReplaySession
from navigator.pipeline.sources import legiscan as L
from navigator.pipeline.sources.base import validate_record
from navigator.pipeline.state import State
from navigator.sources.http import HttpClient, redact_url

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "pipeline"
META = json.loads((FIX / "legiscan.meta.json").read_text(encoding="utf-8"))


def client(st, budget=8000):
    session = ReplaySession.from_file(FIX / "legiscan.json")
    return L.LegiScanClient("TESTKEY", st, HttpClient(delay=0, max_retries=0, session=session), budget=budget), session


@pytest.fixture()
def st(tmp_path):
    with State(tmp_path / "state.db") as s:
        yield s


def test_search_terms_are_the_strong_terms_no_shorter_one_covers():
    terms = L.search_terms()
    assert "AI" not in terms and "artificial intelligence" in terms
    assert "artificial intelligence system" not in terms  # covered by "artificial intelligence"
    for t in terms:
        others = [o for o in terms if o != t]
        assert not any(re.search(rf"(?<![\w-]){re.escape(o)}(?![\w-])", t, re.I) for o in others), t
    qs = L.search_queries(terms, 8)
    assert len(qs) == -(-len(terms) // 8) and qs == L.search_queries(L.search_terms(), 8)  # deterministic
    quoted = lambda queries: sorted(t for q in queries for t in re.findall(r'"([^"]+)"', q))  # noqa: E731
    assert quoted(qs) == quoted(META["queries"]) == sorted(terms)  # the recorded queries cover the same terms
    assert qs[0].count(" OR ") == 7 and qs[0].startswith('"')


def test_changes_intersect_search_with_the_master_list_and_count_queries(st):
    c, session = client(st)
    src = L.LegiScanSource(c, "CA", queries=META["queries"])
    ch = src.changes(None)
    assert {x["bill_key"] for x in ch} == {META["fetched"], *META["others"]}
    assert all(x["change_token"] and x["bill_key"].startswith("us-ca/2025-2026/") for x in ch)
    assert st.queries("legiscan") == len(META["queries"]) + 1 == c.queries_this_run  # searches + master list
    assert not any("TESTKEY" in k for k in session.calls)


def test_fetch_decodes_the_text_and_credits_legiscan(st):
    c, _ = client(st)
    src = L.LegiScanSource(c, "CA", queries=META["queries"])
    src.changes(None)
    before = st.queries("legiscan")
    rec = src.fetch(META["fetched"])
    assert st.queries("legiscan") == before + 2  # getBill + getBillText
    assert validate_record(rec) == []
    assert rec["jurisdiction"] == "US-CA" and rec["bill"] == "AB1018" and rec["session"] == "2025-2026"
    assert rec["source"]["credit"] == "Data from LegiScan (legiscan.com), licensed under CC BY 4.0"
    assert rec["source"]["license"] == "CC BY 4.0" and rec["source"]["change_hash"]
    assert len(rec["versions"]) >= 2 and [v["date"] for v in rec["versions"]] == sorted(v["date"] for v in rec["versions"])
    assert [s["label"] for s in rec["sections"]][:2] == ["Preamble", "Sec. 1"]
    assert "automated decision system" in " ".join(s["text"] for s in rec["sections"]).lower()
    assert rec["urls"]["official"].startswith("https://leginfo.legislature.ca.gov/")


def test_budget_refuses_the_query_that_would_exceed_it(st):
    c, session = client(st, budget=3)
    src = L.LegiScanSource(c, "CA", queries=META["queries"])
    with pytest.raises(L.BudgetExceeded):
        src.changes(None)
    assert st.queries("legiscan") == 3 and len(session.calls) == 3  # the 4th was never sent


def test_seen_change_hashes_report_no_changes_next_time(st):
    c, _ = client(st)
    src = L.LegiScanSource(c, "CA", queries=META["queries"])
    for x in src.changes(None):
        st.record_bill(x["bill_key"], "legiscan", x["change_token"], "h")
    c2, _ = client(st)
    again = L.LegiScanSource(c2, "CA", queries=META["queries"]).changes(None)
    assert again and all(st.unchanged(x["bill_key"], x["change_token"]) for x in again)


def _pdf(text: str) -> bytes:
    """A one-page PDF with `text` in Helvetica (offsets computed, so pypdf reads it)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R /Resources << /Font << /F1 4 0 R >> >> >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def test_decode_html_pdf_and_reject_others():
    html = b"<html><body><p>SECTION 1. The act applies.</p><p>SEC. 2. A deployer shall disclose.</p></body></html>"
    text = L.decode_text({"doc": base64.b64encode(html).decode(), "mime": "text/html"})
    assert text.splitlines()[0] == "SECTION 1. The act applies."
    assert [s["label"] for s in L.split_sections(text)] == ["Sec. 1", "Sec. 2"]
    pdf = L.decode_text({"doc": base64.b64encode(_pdf("SEC. 3. Applies to chatbots.")).decode(), "mime": "application/pdf"})
    assert "SEC. 3. Applies to chatbots." in pdf
    with pytest.raises(L.LegiScanError):
        L.decode_text({"doc": base64.b64encode(b"{\\rtf1 x}").decode(), "mime": "application/rtf"})


def test_sections_keep_the_digest_as_a_preamble():
    t = "AB 1018 Automated decisions.\nDIGEST text\nSECTION 1. Findings.\nSEC. 2. Section 22756 is added.\nSEC. 2.5. More."
    parts = L.split_sections(t)
    assert [p["label"] for p in parts] == ["Preamble", "Sec. 1", "Sec. 2", "Sec. 2.5"]
    assert t[parts[1]["start"]:parts[1]["end"]].startswith("SECTION 1.")


def test_legiscan_key_is_redacted():
    assert "secret" not in redact_url("https://api.legiscan.com/?key=secret&op=getBill&id=1")


def test_html_without_a_declared_charset_is_read_as_utf8():
    from navigator.pipeline.sources.legiscan import html_text
    page = "<html><body><p>Public Employees\u2019 Retirement \u201cAutomated decision system\u201d</p></body></html>"
    assert "Employees\u2019 Retirement \u201cAutomated" in html_text(page.encode("utf-8"))
    assert "Employees\u2019" in html_text(page.encode("cp1252"))  # not UTF-8: read as Windows-1252
