"""FastAPI app. Every route is under /api; the built frontend (frontend/dist) is served at /.

Run locally:
    .venv\\Scripts\\uvicorn app.main:app --port 8000
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import auth, llm, service
from navigator.slice import ontology as onto

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.environ.get("FRONTEND_DIST", ROOT / "frontend" / "dist"))

_state: service.AppState | None = None


def state() -> service.AppState:
    global _state
    if _state is None:
        _state = service.load()
    return _state


@asynccontextmanager
async def lifespan(_app: FastAPI):
    state()  # load the graph once, before the first request
    yield


app = FastAPI(title="AI Legislation Navigator", docs_url="/api/docs", openapi_url="/api/openapi.json",
              lifespan=lifespan)


@app.middleware("http")
async def password_gate(request: Request, call_next):
    path = request.url.path
    if not auth.enabled() or path in auth.OPEN_PATHS or auth.valid(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "sign in required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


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
    overrides: dict[str, str] = Field(default_factory=dict)


class DecisionBody(BaseModel):
    choice: str  # "A" | "B" | "ambiguous"
    rationale: str = Field(min_length=1, max_length=4000)
    cited: list[str] = Field(default_factory=list)
    reviewer: str = Field(default="", max_length=120)


@app.get("/api/health")
def health():
    s = state()
    return {"status": "ok", "bills": len(s.bills), "graph": s.graph_file, "provider": llm.provider_name()}


@app.get("/api/meta")
def meta():
    s = state()
    return {
        "jurisdictions": [{"code": j, "label": s.config["jurisdictions"].get(j, {}).get("label", j),
                           "bills": sum(b["jurisdiction"] == j for b in s.bills)} for j in s.jurisdictions],
        "codes_only": s.codes_only, "provider": llm.provider_name(), "auth": auth.enabled(),
        "profiles": [{"id": k, "label": v} for k, v in (("gr", "Government relations"), ("legal", "Legal"),
                                                         ("tl", "Thought leadership"))],
        "versions": [onto.version_of(ROOT / "ontology" / f) for f in ("nav.ttl", "vocab.ttl", "shapes.ttl")],
        "decisions_reset_on_restart": os.environ.get("DEMO_EPHEMERAL", "") == "1",
    }


@app.post("/api/ask")
def ask(body: AskBody):
    return service.ask(state(), body.question.strip(), body.profile, body.overrides)


@app.get("/api/review")
def review_queue():
    return {"items": service.review_items(state())}


@app.post("/api/review/{provision:path}")
def review_decide(provision: str, body: DecisionBody):
    try:
        return service.decide(state(), provision, body.choice, body.rationale, body.cited, body.reviewer)
    except KeyError:
        raise HTTPException(404, "not in the review queue") from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
def api_not_found(rest: str):
    raise HTTPException(404, "no such API route")


# Frontend ---------------------------------------------------------------------------------

if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    target = (DIST / path).resolve()
    if path and target.is_file() and DIST.resolve() in target.parents:
        return FileResponse(target)
    index = DIST / "index.html"
    if index.exists():
        return FileResponse(index)
    return HTMLResponse("<p>Frontend not built. Run <code>npm run build</code> in frontend/.</p>", status_code=503)
