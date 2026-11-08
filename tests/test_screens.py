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
