"""The screens UI (/navigator): its page and assets, and the Bills and Bill view data, on the
codes-only public fixture graph (no TORF, no pitches)."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
pytestmark = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
HR9715 = "us-fed/119/hr/9715"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from app import main, service
    main._state = service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_password(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)


def test_page_and_assets_are_served(client):
    page = client.get("/navigator")
    assert page.status_code == 200 and "/navigator/navigator.js" in page.text
    assert client.get("/navigator/navigator.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/navigator/navigator.css").status_code == 200
    for bad in ("/navigator/..%2Fmain.py", "/navigator/screens.py"):  # only .js/.css in app/web; else the chat's page
        r = client.get(bad)
        assert "FastAPI" not in r.text and "def " not in r.text


def test_bills_index_lists_every_bill_with_status_and_codes(client):
    d = client.get("/api/bills").json()
    assert len(d["bills"]) == 96 and d["tonal"] is False
    hr = next(b for b in d["bills"] if b["id"] == HR9715)
    assert hr["status"] in {"Law", "Pending", "Vetoed", "Failed"} and hr["sections"] >= 1
    assert hr["codes"] and set(hr["codes"]) <= set(d["codes"])
    assert hr["flagged"] == 1  # its sec-2 has competing readings in the review queue
    assert d["jurisdictions"] == [{"code": "US-federal", "label": d["jurisdictions"][0]["label"]}]
    assert client.get("/api/bills").json() == d  # cached per graph


def test_bill_view_has_provisions_and_flags(client):
    b = client.get(f"/api/bill/{HR9715}").json()
    assert b["name"] and b["provisions"] and b["tonal"] is False
    sec2 = next(p for p in b["provisions"] if p["id"] == f"{HR9715}/sec-2")
    assert sec2["flags"] and sec2["flags"][0]["review_id"] == f"{HR9715}/sec-2" and len(sec2["flags"][0]["readings"]) >= 2
    assert all(p["zone"] is None for p in b["provisions"])  # no TORF in a hosted build
    assert client.get("/api/bill/us-fed/119/hr/1").status_code == 404


def test_compare_rows_are_cited_and_findings_computed(client):
    ids = [HR9715, "us-fed/119/hr/1694", "us-fed/119/hr/nope"]
    d = client.post("/api/compare", json={"ids": ids}).json()
    assert d["ids"] == ids[:2] and len(d["columns"]) == 2 and d["sentences"] == []  # unknown bills are dropped
    hr = d["columns"][0]
    assert hr["name"] and hr["codes"] and all(k["cite"] in d["citations"] for k in hr["codes"])
    assert all(x["cite"] in d["citations"] for c in d["columns"] for x in c["legal_effect"] + c["actors"])
    kinds = {f["kind"] for f in d["findings"]}
    assert "review" in kinds  # H.R. 9715 has a flagged reading
    assert all("intend" not in f["text"] and "biased" not in f["text"] for f in d["findings"])
    w = client.post("/api/compare", json={"ids": ids[:2], "narrate": True}).json()
    assert w["sentences"] and all(c in w["citations"] for s in w["sentences"] for c in s["cites"])
    assert client.post("/api/compare", json={"ids": []}).status_code == 422


def test_whats_changed_reads_movement_from_the_dates(client):
    from datetime import date

    from app import main, screens
    d = screens.changes(main._state, days=730, today=date(2026, 11, 1))
    assert d["items"] and d["since"] == "2024-11-01"
    hr = next(i for i in d["items"] if i["bill_id"] == HR9715)
    assert hr["type"] in {"Introduced", "Status change"} and hr["date"] == "2026-07-15"
    assert set(hr["why"]) == set(screens.READERS) and all(hr["why"].values())
    assert hr["rank"]["arbitrator"] > hr["rank"]["aide"]  # H.R. 9715 carries H05
    assert "H05" in hr["why"]["aaa"]
    assert not any(w in " ".join(hr["why"].values()).lower() for w in ("you should", "must file", "we recommend"))
    assert screens.changes(main._state, days=7, today=date(2020, 1, 1))["items"] == []
    assert client.get("/api/changes?days=30").status_code == 200


def test_data_screen_says_what_is_loaded(client):
    d = client.get("/api/data").json()
    assert d["graph"]["bills"] == 96 and d["jurisdictions"][0]["bills"] == 96
    assert {s["name"] for s in d["sources"]} >= {"LegiScan", "Open States (Plural)"}
    assert any("CC BY 4.0" in s["credit"] for s in d["sources"])


def test_review_queue_lists_cases_and_records_a_decision(client):
    """Last in the module: it records a decision (in a temporary log)."""
    sec2 = f"{HR9715}/sec-2"
    d = client.get("/api/review/cases").json()
    assert [c["id"] for c in d["cases"]] == [sec2] and d["decided"] == 0
    c = client.get(f"/api/review/case/{sec2}").json()
    assert c["bill"] and len(c["readings"]) >= 2 and any(s["id"] == sec2 for s in c["sections"])
    assert client.get("/api/review/case/us-fed/119/hr/1/sec-1").status_code == 404
    r = client.post(f"/api/review/{sec2}", json={"choice": "ambiguous", "rationale": "Both fit (a)(2).", "cited": [sec2],
                                                 "reviewer": "t (AAA staff)"})
    assert r.status_code == 200
    assert client.get("/api/review/cases").json()["cases"] == []
    log = client.get("/api/review/decisions").json()["decisions"]
    assert log[0]["provision"] == sec2 and log[0]["bill"] and log[0]["reviewer"] == "t (AAA staff)"
    assert next(b for b in client.get("/api/bills").json()["bills"] if b["id"] == HR9715)["flagged"] == 0


def test_download_report_for_an_answer(client):
    """The screens' Download report: the chat's Word file for an answer, fetched by the key /api/ask returns."""
    r = client.post("/api/ask", json={"question": "Explain H.R. 9715 in plain English"}).json()
    res = client.get(f"/api/report/{r['report_key']}")
    assert res.status_code == 200 and res.content[:2] == b"PK"  # a .docx is a zip
    assert res.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="navigator-explain-h-r-9715' in res.headers["content-disposition"]
    assert client.get("/api/report/not-a-key").status_code == 404


def test_screens_carry_the_chat_features():
    js = (ROOT / "app" / "web" / "navigator.js").read_text(encoding="utf-8")
    for needle in ("Download report", "function landscapeCard", "meta.starters", "These are sections, not bills", "function theme"):
        assert needle in js, needle
