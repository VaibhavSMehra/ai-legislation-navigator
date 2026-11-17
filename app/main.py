"""FastAPI app. The public JSON API is at the root (/health, /suggestions, /ask, /summarize,
/bills/{id}, /review/...; schema in docs/openapi.json). /api/* holds health, meta and the older
UI routes; the Chainlit UI (app/chainlit_app.py) is mounted at /.

Run locally:
    .venv\\Scripts\\uvicorn app.main:app --port 8000

Every request is logged (method, path, status, duration; exceptions with their traceback).
CORS allows CORS_ORIGINS (default http://localhost:5173 and http://localhost:8080).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, model_validator

from app import auth, llm, presentation, report, screens, service
from navigator.slice import ontology as onto

ROOT = Path(__file__).resolve().parents[1]
CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://localhost:8080").split(",")
                if o.strip()]
JSON_PREFIXES = ("/api/", "/health", "/suggestions", "/ask", "/summarize", "/bills/", "/review/")

if not logging.getLogger().handlers:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app.requests")

_state: service.AppState | None = None

# GRAPH_RELOAD=on: the pipeline bumps data/graph.version after each export; at most once every
# GRAPH_RELOAD_SECONDS (default 60) a request checks it, and a new version is loaded in a background
# thread and swapped in when ready, so requests keep using the old graph meanwhile and nothing restarts.
VERSION_FILE = ROOT / "data" / "graph.version"
_clock = time.monotonic
_reload = {"checked": 0.0, "version": None, "thread": None}


def _graph_version() -> int | None:
    try:
        return int(json.loads(VERSION_FILE.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def state() -> service.AppState:
    global _state
    if _state is None:
        _reload["version"], _reload["checked"] = _graph_version(), _clock()
        _state = service.load()
    elif os.environ.get("GRAPH_RELOAD", "").lower() == "on":
        _maybe_reload()
    return _state


def _maybe_reload() -> None:
    now = _clock()
    if now - _reload["checked"] < float(os.environ.get("GRAPH_RELOAD_SECONDS", "60")):
        return
    _reload["checked"] = now
    version = _graph_version()
    busy = _reload["thread"] is not None and _reload["thread"].is_alive()
    if version is None or version == _reload["version"] or busy:
        return

    def load() -> None:
        global _state
        try:
            new = service.load()
        except Exception:  # noqa: BLE001 - keep serving the old graph; try again at the next check
            log.exception("graph reload to version %s failed; still serving version %s", version, _reload["version"])
            return
        _state, _reload["version"] = new, version
        log.info("graph reloaded: version %s, %d bills", version, len(new.bills))

    _reload["thread"] = threading.Thread(target=load, name="graph-reload", daemon=True)
    _reload["thread"].start()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    s = state()  # load the graph once, before the first request
    if s.semantic is not None:  # load the embedding model now, not on the first question (~10 s)
        threading.Thread(target=s.semantic.qvecs, args=("warm up",), daemon=True).start()
    if llm.chat_mode() == "conversational":  # load the local model and its prompt now, not on the first question
        from app import planner
        threading.Thread(target=planner.warm, daemon=True).start()
    yield


app = FastAPI(title="AI Legislation Navigator", version="0.4.0", docs_url="/api/docs", openapi_url="/api/openapi.json",
              description="Find AI provisions in U.S. bills and answer questions with every sentence cited to bill "
                          "text. Topic labels are bare taxonomy codes; no model API is called (LLM_PROVIDER=none).",
              lifespan=lifespan)


@app.middleware("http")
async def password_gate(request: Request, call_next):
    path = request.url.path
    if not auth.enabled() or path in auth.OPEN_PATHS or auth.valid(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    if path.startswith(JSON_PREFIXES):
        return JSONResponse({"detail": "sign in required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log every request. An unhandled exception becomes a JSON 500 here, inside the CORS layer, so
    the browser sees the error instead of a CORS failure ("Failed to fetch")."""
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.exception("%s %s -> 500 in %.0f ms", request.method, request.url.path, (time.perf_counter() - t0) * 1000)
        return JSONResponse({"detail": "internal error; see the server log"}, status_code=500)
    log.info("%s %s -> %d in %.0f ms", request.method, request.url.path, response.status_code,
             (time.perf_counter() - t0) * 1000)
    return response


# Added last, so it's the outermost layer: preflights are answered before the password gate,
# and every response (401s and 500s included) carries the CORS headers.
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type"])


@app.get("/login", include_in_schema=False)
def login_form():
    if not auth.enabled():
        return RedirectResponse("/", status_code=303)
    return HTMLResponse(auth.login_page())


@app.post("/login", include_in_schema=False)
async def login(request: Request):
    form = parse_qs((await request.body()).decode("utf-8", "replace"))
    if not auth.check_password((form.get("password") or [""])[0]):
        return HTMLResponse(auth.login_page("That password didn't work."), status_code=401)
    resp = RedirectResponse("/", status_code=303)
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(auth.COOKIE, auth.make_token(), max_age=auth.MAX_AGE, httponly=True, samesite="lax", secure=https)
    return resp


@app.post("/logout", include_in_schema=False)
def logout():
    resp = RedirectResponse("/login" if auth.enabled() else "/", status_code=303)
    resp.delete_cookie(auth.COOKIE)
    return resp


# API --------------------------------------------------------------------------------------

class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    profile: str = "legal"
    role: str = Field(default="", max_length=20)  # the reader under "Viewing as" (config/roles.yaml); optional
    overrides: dict[str, str] = Field(default_factory=dict)
    # Earlier turns, oldest first, each the "turn" an answer returned (CHAT_MODE=conversational).
    history: list[dict] = Field(default_factory=list, max_length=10)


class DecisionBody(BaseModel):
    choice: str  # "A" | "B" | "ambiguous"
    rationale: str = Field(min_length=1, max_length=4000)
    cited: list[str] = Field(default_factory=list)
    reviewer: str = Field(default="", max_length=120)


class SummarizeBody(BaseModel):
    topic: str = Field(default="", max_length=200, description="A taxonomy code (e.g. H05) or a term (e.g. deepfakes)")
    bill_ids: list[str] = Field(default_factory=list, max_length=25,
                                description='Bill IDs ("us-fed/119/hr/9715") or labels ("H.R. 9715")')
    profile: str = "legal"

    @model_validator(mode="after")
    def one_subject(self):
        if bool(self.topic.strip()) == bool(self.bill_ids):
            raise ValueError("give either topic or bill_ids")
        return self


class ReviewDecisionBody(BaseModel):
    provision_id: str
    choice: Literal["A", "B", "ambiguous"]
    rationale: str = Field(min_length=1, max_length=4000)
    cited: list[str] = Field(default_factory=list, description="Provision IDs relied on (default: the provision)")
    reviewer: str = Field(default="", max_length=120)


class Slim(BaseModel):
    answer: dict
    citations: list[dict]
    slots: dict


@app.get("/api/health", include_in_schema=False)
def health_light():
    """Liveness for the hosting platform (Render): doesn't depend on Ollama."""
    s = state()
    return {"status": "ok", "bills": len(s.bills), "graph": s.graph_file, "provider": llm.provider_name()}


# Public API -------------------------------------------------------------------------------

@app.get("/health", tags=["status"])
def health():
    """Graph loaded, and Ollama reachable with the model pulled (required only if LLM_PROVIDER=ollama).
    503 when a required part is down."""
    ok, report = service.health(_state)
    return JSONResponse(report, status_code=200 if ok else 503)


@app.get("/suggestions", tags=["ask"])
def suggestions():
    return {"suggestions": service.suggestions()}


@app.post("/ask", tags=["ask"], response_model=Slim)
def ask_public(body: AskBody):
    """Answer a question: cited sentences, the citations they use, and the slots read from it."""
    return service.slim(service.ask(state(), body.question.strip(), body.profile, body.overrides,
                                    history=body.history[-3:]))


@app.post("/summarize", tags=["ask"], response_model=Slim)
def summarize(body: SummarizeBody):
    """A cited summary of a topic, or of one or more bills (one fact per bill)."""
    r = service.summarize(state(), body.topic.strip(), body.bill_ids, body.profile)
    if body.bill_ids and not r["route"].get("bills"):
        raise HTTPException(404, f"no such bills: {', '.join(body.bill_ids)}")
    return service.slim(r)


@app.get("/bills/{bill_id:path}", tags=["bills"])
def bill(bill_id: str):
    """One bill (e.g. us-fed/119/hr/9715): metadata, official links, AI provisions with topic codes."""
    if (b := service.bill_detail(state(), bill_id)) is None:
        raise HTTPException(404, "no such bill")
    return b


@app.get("/review/pending", tags=["review"])
def review_pending():
    """Provisions with competing readings waiting for a decision."""
    return {"items": service.review_items(state())}


@app.post("/review/decision", tags=["review"])
def review_decision(body: ReviewDecisionBody):
    try:
        return service.decide(state(), body.provision_id, body.choice, body.rationale,
                              body.cited or [body.provision_id], body.reviewer)
    except KeyError:
        raise HTTPException(404, "not an open case in Interpretation Notes") from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


# Frontend API (/api) ------------------------------------------------------------------------


@app.get("/api/meta", include_in_schema=False)
def meta():
    s = state()
    return {
        "jurisdictions": [{"code": j, "label": s.config["jurisdictions"].get(j, {}).get("label", j),
                           "bills": sum(b["jurisdiction"] == j for b in s.bills)} for j in s.jurisdictions],
        "codes_only": s.codes_only, "provider": llm.provider_name(), "chat_mode": llm.chat_mode(), "auth": auth.enabled(),
        "profiles": [{"id": k, "label": v} for k, v in (("gr", "Government relations"), ("legal", "Legal"),
                                                         ("tl", "Thought leadership"))],
        "versions": [onto.version_of(ROOT / "ontology" / f) for f in ("nav.ttl", "vocab.ttl", "shapes.ttl")],
        "decisions_reset_on_restart": os.environ.get("DEMO_EPHEMERAL", "") == "1",
        "suggestions": service.suggestions(), "request_timeout_seconds": service.request_timeout(),
        "counts": service.counts(s), "starters": service.starters(), "ui_text": service.ui_text(),
        "roles": [{"id": k, "label": v.get("label", k), "description": " ".join(str(v.get("description", "")).split())}
                  for k, v in service.roles().items()],
    }


@app.post("/api/ask", include_in_schema=False)
def ask(body: AskBody):
    s = state()
    r = service.ask(s, body.question.strip(), body.profile, body.overrides, history=body.history[-3:], role=body.role or None)
    key = uuid.uuid4().hex
    _answers[key] = r
    while len(_answers) > KEEP_ANSWERS:
        _answers.popitem(last=False)
    return {**r, "turn": service.turn(s, r), "report_key": key}


# The screens' "Download report": the same Word file the chat builds (app/report.py) for a recent
# answer, kept here by key so the report quotes exactly what was shown, without asking again.
KEEP_ANSWERS = 50
_answers: OrderedDict[str, dict] = OrderedDict()


@app.get("/api/report/{key}", include_in_schema=False)
def answer_report(key: str):
    r = _answers.get(key)
    if r is None:
        raise HTTPException(404, "That answer is too old to export; ask it again for a report.")
    s = state()
    when = datetime.now(timezone.utc)
    data = report.build(s, r, presentation.build(s, r, 0.0), when)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{report.filename(r["question"], when)}"'})


@app.get("/api/review", include_in_schema=False)
def review_queue():
    return {"items": service.review_items(state())}


@app.get("/api/review/cases", include_in_schema=False)
def review_cases():
    """The Review queue screen's list: every open case, without its full card."""
    return screens.review_cases(state())


@app.get("/api/review/decisions", include_in_schema=False)
def review_decisions():
    """Every recorded reviewer decision, newest first (the screen's audit log and export)."""
    return {"decisions": screens.decisions(state())}


@app.get("/api/review/case/{case_id:path}", include_in_schema=False)
def review_case(case_id: str):
    """One open case: its readings, section text, and the bill's sections to cite."""
    if (c := screens.review_case(state(), case_id)) is None:
        raise HTTPException(404, "not an open case")
    return c


@app.post("/api/review/{provision:path}", include_in_schema=False)
def review_decide(provision: str, body: DecisionBody):
    try:
        return service.decide(state(), provision, body.choice, body.rationale, body.cited, body.reviewer)
    except KeyError:
        raise HTTPException(404, "not an open case in Interpretation Notes") from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@app.get("/api/bills", include_in_schema=False)
def bills_index():
    """Every loaded bill for the Bills screen: status, topic codes, flagged readings."""
    return screens.bills_index(state())


class CompareBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=screens.MAX_COMPARE)
    narrate: bool = False


@app.post("/api/compare", include_in_schema=False)
def compare_bills(body: CompareBody):
    """The Compare screen: rows per bill, each cited; computed findings; the write-up when asked."""
    return screens.compare(state(), body.ids, body.narrate)


@app.get("/api/changes", include_in_schema=False)
def changes(days: int = 30):
    """What's Changed: bills that moved in the last `days` days, with "why it matters" per reader."""
    return screens.changes(state(), max(1, min(days, 730)))


@app.get("/api/data", include_in_schema=False)
def data_status():
    """The Data screen: what's loaded, the graph version, recent pipeline runs, API use, sources."""
    return screens.data_status(state())


@app.get("/api/bill/{bill_id:path}", include_in_schema=False)
def bill_view(bill_id: str):
    """One bill for the Bill view screen: provisions with topic codes, zones and flagged readings."""
    if (b := screens.bill_view(state(), bill_id)) is None:
        raise HTTPException(404, "no such bill")
    return b


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
def api_not_found(rest: str):
    raise HTTPException(404, "no such API route")


# UI -----------------------------------------------------------------------------------------
# The screens UI (app/web/, after the UI Mockup Handoff V3 layout) is at /navigator, beside the chat.

WEB = ROOT / "app" / "web"


@app.get("/navigator", include_in_schema=False)
def navigator_page():
    return HTMLResponse((WEB / "navigator.html").read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@app.get("/navigator/{asset}", include_in_schema=False)
def navigator_asset(asset: str):
    kinds = {".js": "text/javascript", ".css": "text/css"}
    path = (WEB / asset).resolve()
    if path.parent != WEB.resolve() or path.suffix not in kinds or not path.exists():
        raise HTTPException(404, "not found")
    return Response(path.read_bytes(), media_type=kinds[path.suffix], headers={"Cache-Control": "no-cache"})


# Chainlit serves the UI at / (app/chainlit_app.py). Mounted last, so the routes above win.
# NO_UI=1 skips it (tests of the JSON API, or a headless deployment).

if os.environ.get("NO_UI") != "1":
    from chainlit.utils import mount_chainlit

    mount_chainlit(app=app, target=str(ROOT / "app" / "chainlit_app.py"), path="/")
