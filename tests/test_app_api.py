"""HTTP API (FastAPI TestClient) and the password gate. Uses the codes-only public graph."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
pytestmark = pytest.mark.skipif(not PUBLIC.exists(), reason="public graph not built")
SEC2 = "us-fed/119/hr/9715/sec-2"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from app import main, service
    main._state = service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")
    with TestClient(main.app) as c:
        yield c


def test_health_and_meta(client, monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    assert client.get("/api/health").json()["status"] == "ok"
    m = client.get("/api/meta").json()
    assert m["codes_only"] and m["provider"] == "none" and m["jurisdictions"][0]["bills"] == 96


def test_ask_returns_cited_json(client, monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    r = client.post("/api/ask", json={"question": "Which federal bills address AI in arbitration or dispute resolution?",
                                      "profile": "gr"}).json()
    assert SEC2 in r["citations"] and r["readings"][SEC2] and r["profile"] == "gr"
    assert client.post("/api/ask", json={"question": ""}).status_code == 422


def test_review_flow_and_unknown_routes(client, monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    items = client.get("/api/review").json()["items"]
    assert [i["id"] for i in items] == [SEC2]
    bad = client.post(f"/api/review/{SEC2}", json={"choice": "C", "rationale": "x", "cited": [SEC2]})
    assert bad.status_code == 422
    assert client.post("/api/review/us-fed/119/hr/1/sec-1", json={"choice": "A", "rationale": "x"}).status_code == 404
    ok = client.post(f"/api/review/{SEC2}", json={"choice": "ambiguous", "rationale": "Both readings fit (a)(2).",
                                                  "cited": [SEC2], "reviewer": "t"})
    assert ok.status_code == 200 and ok.json()["choice"] == "ambiguous"
    assert client.get("/api/review").json()["items"] == []
    assert client.get("/api/nope").status_code == 404


def test_password_gate(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret-demo")
    monkeypatch.setenv("SESSION_SECRET", "k" * 32)
    client.cookies.clear()
    assert client.get("/api/health").status_code == 200  # host health check stays open
    assert client.get("/api/meta").status_code == 401
    page = client.get("/", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/login"
    assert client.post("/login", data={"password": "wrong"}, follow_redirects=False).status_code == 401
    ok = client.post("/login", data={"password": "s3cret-demo"}, follow_redirects=False)
    cookie = ok.headers["set-cookie"].lower()
    assert ok.status_code == 303 and "httponly" in cookie and "s3cret" not in cookie
    assert client.get("/api/meta").status_code == 200
    client.cookies.clear()  # only the forged cookie: set() alone can keep the valid one alongside it
    client.cookies.set("ailn_session", "9999999999.forged")
    assert client.get("/api/meta").status_code == 401


def test_tokens_expire():
    from app import auth
    t = auth.make_token(now=1000)
    assert auth.valid(t, now=1001) and not auth.valid(t, now=1000 + auth.MAX_AGE + 1)
