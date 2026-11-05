"""Open States source (state bills): per-session bulk JSON for the backfill, the v3 API for
session dates (and, later, nightly updates).

API and bulk downloads only; legislature websites are never scraped. The bulk files need a
logged-in download at open.pluralpolicy.com/data/session-json/, so they are downloaded by hand
into data/raw/openstates/ (one folder per session, as Plural names it: AR_2025_json_<id>/AR/2025/
AR_2025_bills.json) and read from there. Each bill carries its full text (raw_text), extracted
by Open States from the legislature's document; a bill without text can't be screened and is
skipped (counted). The key comes from OPENSTATES_API_KEY (.env), is sent only as the X-API-KEY
header (never in a URL), and is never printed or logged.

Backfill (OpenStatesBulk), per state, the newest session in data/raw/openstates/:
  1. screen   the same filter LegiScan's search applies: the Strong vocabulary terms
              (legiscan.search_terms, word-bounded, case-insensitive) anywhere in the title or
              text. Bills that pass go on to the pipeline's unit rules (Processor), unchanged.
  2. key      us-<st>/<start year>-<end year>/<type>/<number>, the session years read once from
              the API (1 request per state, cached in data/processed/openstates_sessions.json),
              so the key is the one LegiScan gives the same bill.
  3. match    a bill state.db already has from LegiScan is matched, not duplicated: its Open States
              id is mapped to the existing key (source_ids) and it isn't fetched again.
  4. changes  change_token = hash of the bill's text, title and latest action; an unchanged bill is
              skipped on the next run (idempotent; a stopped run resumes on the same tokens).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

from navigator.pipeline.sources import legiscan as LS
from navigator.pipeline.sources.base import Change, Source, sha256
from navigator.pipeline.state import State
from navigator.slice import ids
from navigator.sources.http import HttpClient
from navigator.sources.urls import official_urls

ROOT = Path(__file__).resolve().parents[4]
API = "https://v3.openstates.org"
BULK = ROOT / "data" / "raw" / "openstates"
SESSIONS = ROOT / "data" / "processed" / "openstates_sessions.json"
SCHEMA_VERSION = "bill-json/1"
# The lower chamber's name where it isn't "House".
ASSEMBLY = {"CA", "NV", "NY", "WI", "NJ"}
CREDIT = "Data from Open States (openstates.org), a Plural project"
# Draft requests, not bills: Montana's "LC 1224" becomes an HB or SB when introduced (and would
# duplicate it); they almost never have text.
DRAFT_TYPES = {"lc"}


class OpenStatesError(RuntimeError):
    pass


def load_api_key() -> str:
    load_dotenv(ROOT / ".env")
    key = (os.getenv("OPENSTATES_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("Set OPENSTATES_API_KEY in .env.")
    return key


def config() -> dict:
    return yaml.safe_load((ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8")).get("openstates", {})


class OpenStatesClient:
    """The v3 API. Every request is counted in state.db (api_usage, source "openstates") before it
    is sent; `budget` caps the requests one client (one run) may make."""

    def __init__(self, api_key: str, state: State, http: HttpClient | None = None, budget: int | None = None) -> None:
        self._key = api_key
        self.state = state
        self.http = http or HttpClient(delay=1.0, max_retries=2)
        self.budget = budget
        self.requests_this_run = 0

    def __repr__(self) -> str:
        return "OpenStatesClient()"  # keep the key out of reprs

    def get(self, path: str, **params) -> dict:
        if self.budget is not None and self.requests_this_run >= self.budget:
            raise LS.BudgetExceeded(f"Open States budget reached: {self.requests_this_run} of {self.budget} requests this run")
        self.state.count_queries("openstates")  # counted before sending: a failed request still costs one
        self.requests_this_run += 1
        return self.http.get(f"{API}{path}", params=params, headers={"X-API-KEY": self._key}).json()

    def sessions(self, st: str) -> list[dict]:
        """The state's legislative sessions: [{identifier, name, start_date, end_date, classification}]."""
        j = self.get(f"/jurisdictions/ocd-jurisdiction/country:us/state:{st.lower()}/government",
                     include="legislative_sessions")
        return j.get("legislative_sessions") or []


# Bulk files ---------------------------------------------------------------------------------

def bulk_files(root: Path = BULK) -> dict[str, list[Path]]:
    """state -> its downloaded session files (<ST>_<session>_bills.json), newest download last."""
    out: dict[str, list[Path]] = {}
    for f in sorted(root.glob("*/*/*/*_bills.json"), key=lambda p: p.stat().st_mtime):
        out.setdefault(f.parent.parent.name.upper(), []).append(f)
    return out


def generated_at(bill_file: Path) -> str:
    """The export time from the README beside the session folder ("" if absent)."""
    readme = bill_file.parents[2] / "README"
    m = re.search(r"Generated At:\s*(\S+ \S+)", readme.read_text(encoding="utf-8")) if readme.exists() else None
    return m[1] if m else ""


def downloaded_at(bill_file: Path) -> str:
    """When the file was downloaded (its modification time, UTC): the record's retrieval time."""
    t = datetime.fromtimestamp(bill_file.stat().st_mtime, tz=timezone.utc)
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def session_years(sessions: list[dict], identifier: str) -> str:
    """"2025-2025" for the session's start and end years (LegiScan's label for the same session)."""
    s = next((x for x in sessions if x.get("identifier") == identifier), None)
    if s is None or not s.get("start_date"):
        raise OpenStatesError(f"session {identifier!r} has no start date in the API")
    start = s["start_date"][:4]
    end = (s.get("end_date") or s["start_date"])[:4]
    return f"{start}-{end}"


def screen_pattern(terms: list[str]) -> re.Pattern:
    """LegiScan's search terms as one word-bounded, case-insensitive pattern (its search ignores case)."""
    alts = sorted((re.escape(t).replace(r"\ ", r"\s+") for t in terms), key=len, reverse=True)
    return re.compile(r"(?<![\w-])(?:" + "|".join(alts) + r")(?![\w-])", re.I)


def change_token(b: dict) -> str:
    """What decides whether a bill changed: its text, title and latest action."""
    acts = sorted(b.get("actions") or [], key=lambda a: a.get("order", 0))
    last = acts[-1] if acts else {}
    return "sha256:" + sha256(json.dumps([b.get("raw_text") or "", b.get("title") or "",
                                          last.get("date", ""), last.get("description", "")], ensure_ascii=False))


# The source ---------------------------------------------------------------------------------

class OpenStatesBulk(Source):
    """Backfill from the downloaded bulk files of `states` (the newest file per state)."""

    name = "openstates"

    def __init__(self, client: OpenStatesClient, states: list[str], root: Path = BULK,
                 sessions_path: Path = SESSIONS, terms: list[str] | None = None) -> None:
        self.client, self.state = client, client.state
        self.states = [s.upper() for s in states]
        self.root, self.sessions_path = root, sessions_path
        self.pattern = screen_pattern(terms if terms is not None else LS.search_terms())
        self.bills: dict[str, tuple[dict, Path]] = {}  # bill key -> (bulk bill, its file)
        self.stats: dict[str, dict] = {}                # state -> counts, for the run report

    def _sessions(self, st: str) -> list[dict]:
        cache = json.loads(self.sessions_path.read_text(encoding="utf-8")) if self.sessions_path.exists() else {}
        if st not in cache:
            cache[st] = self.client.sessions(st)
            self.sessions_path.parent.mkdir(parents=True, exist_ok=True)
            self.sessions_path.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
        return cache[st]

    def changes(self, since: str | None) -> list[Change]:
        """Every AI-screened bill of each state's newest bulk file; `since` is unused (the change
        token says what changed)."""
        files = bulk_files(self.root)
        out: list[Change] = []
        for st in self.states:
            if st not in files:
                self.stats[st] = {"file": None}
                continue
            f = files[st][-1]
            bills = json.loads(f.read_text(encoding="utf-8"))
            label = session_years(self._sessions(st), f.parent.name)
            s = {"file": f.name, "session": label, "bills": len(bills), "drafts": 0, "no_text": 0, "screened_out": 0,
                 "candidates": 0, "matched_legiscan": 0, "unparsed_number": 0}
            for b in bills:
                if b["identifier"].split()[0].lower() in DRAFT_TYPES:
                    s["drafts"] += 1
                    continue
                text = b.get("raw_text") or ""
                if not text.strip():
                    s["no_text"] += 1
                    continue
                if not self.pattern.search(f"{b.get('title', '')}\n{text}"):
                    s["screened_out"] += 1
                    continue
                try:
                    btype, number = LS._number(b["identifier"])
                except ValueError:
                    s["unparsed_number"] += 1
                    continue
                key = ids.bill_id(f"us-{st.lower()}", label, btype, number)
                s["candidates"] += 1
                known = self.state.bill(key)
                if known and known.get("source") == "legiscan":  # LegiScan's record stays; ids are linked
                    self.state.map_id(self.name, b["id"], key)
                    s["matched_legiscan"] += 1
                    continue
                self.bills[key] = (b, f)
                out.append({"bill_key": key, "change_token": change_token(b), "version_hint": None})
            self.stats[st] = s
        return sorted(out, key=lambda c: c["bill_key"])

    def fetch(self, bill_key: str) -> dict:
        b, f = self.bills[bill_key]
        rec = build_record(b, bill_key, f)
        self.state.map_id(self.name, b["id"], bill_key)
        return rec

    @staticmethod
    def saved_token(rec: dict) -> str | None:
        return (rec.get("source") or {}).get("change_token")


def build_record(b: dict, bill_key: str, bill_file: Path) -> dict:
    """A bill record from an Open States bulk bill, in the shape data/bills/*.json uses."""
    st = bill_key.split("/")[0][3:].upper()
    jurisdiction, session = f"US-{st}", bill_key.split("/")[1]
    text = LS.normalize_text(b.get("raw_text") or "")
    content_hash = "sha256:" + sha256(text)
    btype, number = LS._number(b["identifier"])
    acts = sorted(b.get("actions") or [], key=lambda a: a.get("order", 0))
    vs = b.get("versions") or []
    versions = []
    for k, v in enumerate(vs):
        link = (v.get("links") or [{}])[0]
        versions.append({"version": (v.get("note") or "text").lower(), "version_id": ids.version_id(bill_key, f"os{k}"),
                         "date": (v.get("date") or "")[:10], "source_url": link.get("url", ""),
                         "content_hash": None, "mime": link.get("media_type", "")})
    if not versions:
        versions = [{"version": "text", "version_id": ids.version_id(bill_key, "os0"), "date": "",
                     "source_url": b.get("raw_text_url") or "", "content_hash": None, "mime": ""}]
    versions.sort(key=lambda v: v["date"])  # oldest first; undated versions keep their order
    versions[-1]["content_hash"] = content_hash  # raw_text is extracted from the newest version
    parts = LS.split_sections(text, jurisdiction)
    node_ids = ids.section_ids(bill_key, [(k, p["label"]) for k, p in enumerate(parts)])
    sections = []
    for k, p in enumerate(parts):
        body = text[p["start"]:p["end"]].strip()
        sections.append({"id": node_ids[k], "source_ref": f"openstates:{b['id']}#{k}", "label": p["label"],
                         "heading": "", "section_index": k, "chars": len(body), "text": body,
                         "text_sha256": sha256(body)})
    chamber = {"upper": "Senate", "lower": "Assembly" if st in ASSEMBLY else "House"}.get(b.get("chamber", ""), "")
    official = official_urls(jurisdiction, session, btype, number) or {}
    source_page = ((b.get("sources") or [{}])[0]).get("url", "")
    return {
        "schema_version": SCHEMA_VERSION, "id": bill_key, "jurisdiction": jurisdiction, "session": session,
        "chamber": chamber, "bill_type": btype, "bill_type_label": btype, "number": number,
        "version": versions[-1]["version"], "version_id": versions[-1]["version_id"], "bill": b["identifier"],
        "title": b.get("title", ""), "description": ((b.get("abstracts") or [{}])[0]).get("abstract", ""),
        "introduced_date": (acts[0].get("date") or "")[:10] if acts else "",
        "latest_action": {"date": (acts[-1].get("date") or "")[:10], "text": acts[-1].get("description", "")}
                         if acts else {"date": "", "text": ""},
        "status": None, "status_date": (acts[-1].get("date") or "")[:10] if acts else "",
        "sponsors": [s.get("name", "") for s in sorted(b.get("sponsors") or [], key=lambda s: not s.get("primary"))],
        "cosponsor_count": max(0, len(b.get("sponsors") or []) - 1),
        "committees": [], "companions": [], "companion_ids": [],
        "urls": {"official": official.get("page", "") or source_page, "official_text": official.get("text", "")
                 or b.get("raw_text_url") or "", "openstates": f"https://open.pluralpolicy.com/{st.lower()}/bills/"
                 f"{b.get('legislative_session')}/{b['identifier'].replace(' ', '')}/", "state_link": source_page},
        "source": {"name": "openstates", "credit": CREDIT, "openstates_id": b["id"],
                   "bulk_file": bill_file.name, "exported_at": generated_at(bill_file),
                   "bill_text": f"Open States raw_text ({b.get('raw_text_url') or 'newest version'})",
                   "change_token": change_token(b), "retrieved_at": downloaded_at(bill_file),
                   "content_hash": content_hash},
        "versions": versions,
        "sections": sections,
    }
