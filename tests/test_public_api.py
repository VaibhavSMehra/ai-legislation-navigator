"""Public JSON API at the root (/health, /suggestions, /ask, /summarize, /bills, /review), CORS and
request logging. Codes-only public graph, provider "none"; Ollama is never called."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
pytestmark = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
SEC2 = "us-fed/119/hr/9715/sec-2"
ARB = "Which federal bills address AI in arbitration or dispute resolution?"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from app import main, service
    main._state = service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")
    with TestClient(main.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "none")


def test_health_reports_graph_and_ollama(client, monkeypatch):
    from app import service
    monkeypatch.setattr(service.yaml, "safe_load", _llm_cfg_pointing_at("http://127.0.0.1:9"))  # nothing listens
    h = client.get("/health")
    body = h.json()
    assert h.status_code == 200 and body["graph"]["ok"] and body["graph"]["bills"] == 96
    assert body["ollama"] == {**body["ollama"], "required": False, "ok": False, "reachable": False}
    monkeypatch.setenv("LLM_PROVIDER", "ollama")  # now the model is required, so the app is degraded
    h = client.get("/health")
    assert h.status_code == 503 and h.json()["status"] == "degraded" and h.json()["request_timeout_seconds"] == 300


def _llm_cfg_pointing_at(url):
    import yaml
    real = yaml.safe_load

    def load(text):
        data = real(text)
        if isinstance(data, dict) and "ollama" in data:
            data["ollama"]["base_url"] = url
        return data
    return load


def test_suggestions_match_meta(client):
    s = client.get("/suggestions").json()["suggestions"]
    assert len(s) == 6 and s == client.get("/api/meta").json()["suggestions"]


def test_ask_returns_answer_citations_slots(client):
    r = client.post("/ask", json={"question": ARB})
    body = r.json()
    assert r.status_code == 200 and set(body) == {"answer", "citations", "slots"}
    assert body["answer"]["text"] and all(s["cites"] for s in body["answer"]["sentences"])
    ids = [c["id"] for c in body["citations"]]
    assert SEC2 in ids and len(ids) == len(set(ids))
    assert {c for s in body["answer"]["sentences"] for c in s["cites"]} == set(ids)  # every cite resolves
    assert body["slots"]["type"] == "lookup" and body["slots"]["codes"] == ["H05", "H06"]
    assert client.post("/ask", json={}).status_code == 422


def test_summarize_topic_and_bills(client):
    t = client.post("/summarize", json={"topic": "H05"}).json()
    assert SEC2 in [c["id"] for c in t["citations"]] and all(s["cites"] for s in t["answer"]["sentences"])
    b = client.post("/summarize", json={"bill_ids": ["us-fed/119/hr/9715", "S. 3193", "H.R. 1"]}).json()
    assert b["slots"]["bills"] == ["H.R. 9715", "S. 3193"] and b["slots"]["unknown"] == ["H.R. 1"]
    assert {c["bill_id"] for c in b["citations"]} == {"us-fed/119/hr/9715", "us-fed/119/s/3193"}
    assert client.post("/summarize", json={"bill_ids": ["nope"]}).status_code == 404
    assert client.post("/summarize", json={}).status_code == 422
    assert client.post("/summarize", json={"topic": "H05", "bill_ids": ["S. 3193"]}).status_code == 422


def test_bill_detail(client):
    b = client.get("/bills/us-fed/119/hr/9715").json()
    assert b["bill"] == "H.R. 9715" and b["official_url"].startswith("https://www.congress.gov/")
    sec = next(p for p in b["provisions"] if p["id"] == SEC2)
    assert "arbitration" in sec["text"].lower() and {"code": "H05", "status": "pending_review"} in sec["topics"]
    assert all(set(t) == {"code", "status"} for p in b["provisions"] for t in p["topics"])  # codes only, no titles
    assert client.get("/bills/us-fed/119/hr/1").status_code == 404


def test_review_pending_and_decision(client):
    assert [i["id"] for i in client.get("/review/pending").json()["items"]] == [SEC2]
    bad = client.post("/review/decision", json={"provision_id": SEC2, "choice": "C", "rationale": "x"})
    assert bad.status_code == 422
    missing = client.post("/review/decision", json={"provision_id": "us-fed/119/hr/1/sec-1", "choice": "A",
                                                   "rationale": "x"})
    assert missing.status_code == 404
    ok = client.post("/review/decision", json={"provision_id": SEC2, "choice": "A", "rationale": "(a)(1) is a list."})
    assert ok.status_code == 200 and ok.json()["cited"] == [SEC2]
    assert client.get("/review/pending").json()["items"] == []


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:8080"])
def test_cors_allows_dev_origins(client, origin):
    pre = client.options("/ask", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                          "Access-Control-Request-Headers": "content-type"})
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == origin
    r = client.get("/suggestions", headers={"Origin": origin})
    assert r.headers["access-control-allow-origin"] == origin


def test_cors_rejects_other_origins(client):
    r = client.get("/suggestions", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_headers_survive_the_password_gate(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "pw")
    client.cookies.clear()
    r = client.get("/suggestions", headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert client.get("/health").status_code in (200, 503)  # open, like /api/health


def test_requests_and_exceptions_are_logged_with_json_500(client, monkeypatch, caplog):
    from app import service
    caplog.set_level(logging.INFO, logger="app.requests")
    client.get("/suggestions")
    assert any("GET /suggestions -> 200 in" in r.getMessage() for r in caplog.records)

    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(service, "suggestions", boom)
    r = client.get("/suggestions", headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 500 and r.json()["detail"].startswith("internal error")
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"  # not a CORS failure
    err = [x for x in caplog.records if "GET /suggestions -> 500" in x.getMessage()]
    assert err and err[0].exc_info and "kaboom" in str(err[0].exc_info[1])


def test_schema_lists_the_public_routes(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    assert set(paths) == {"/health", "/suggestions", "/ask", "/summarize", "/bills/{bill_id}", "/review/pending",
                          "/review/decision"}


def test_exported_docs_are_current(client):
    import json
    docs = ROOT / "docs"
    assert json.loads((docs / "openapi.json").read_text(encoding="utf-8")) == client.get("/api/openapi.json").json(), \
        "run python scripts/export_api_docs.py"
    examples = json.loads((docs / "api_examples.json").read_text(encoding="utf-8"))["examples"]
    assert len(examples) == 7 and all(e["status"] == 200 for e in examples)
