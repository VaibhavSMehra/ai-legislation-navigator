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
  2. key      us-<st>/<session label>/<type>/<number>, the session years read once from the API
              (1 request per state, cached in data/processed/openstates_sessions.json). A label
              state.db already has for the state and those years is used as it stands, so the key
              is the one LegiScan gives the same bill even when the dates differ (a two-year
              session the API starts in December 2024 is LegiScan's 2025-2026).
  3. match    a bill state.db already has from LegiScan is matched, not duplicated: its Open States
              id is mapped to the existing key (source_ids) and it isn't fetched again. The exception
              is a LegiScan record with no AI sections: over 1,000 of them are AI bills whose text
              came through as one block that the screen then lost, so Open States' text replaces
              the record, under the same key ("replaced_legiscan").
  4. changes  change_token = hash of the bill's text, title and latest action; an unchanged bill is
              skipped on the next run (idempotent; a stopped run resumes on the same tokens).

Nightly (update_states; python -m navigator.pipeline update-states): the API's /bills with
updated_since = each state's last run, current sessions only, within config/pipeline.yaml's
openstates.nightly_budget and with a pause between requests. The API carries no bill text, so:
  status      a tracked bill with a newer latest action is updated in place (record and graph). The
              text didn't change, so nothing is classified, and state.db's bills row is left alone:
              it holds LegiScan's change_hash, which step 3's checks compare.
  needs_text  a tracked bill with a newer version, and an untracked bill whose title has an AI term,
              are noted (state.db, needs_text) for the next bulk file or LegiScan check.
  no change   updated_at also moves when nothing a reader sees did: those bills are skipped. Only a
              newer action date counts, because the two sources word the same action differently.
Bills come oldest change first, and a state's cursor follows them: a run stopped by the budget or
the API's daily limit (250 requests on the free key) keeps its place, even inside a state, and the
states waited on longest go first the next night, so a busy state still finishes.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

from navigator.pipeline.sources import legiscan as LS
from navigator.pipeline.sources.base import Change, Source, sha256
from navigator.pipeline.state import State, utc_now
from navigator.pipeline.store import RecordStore
from navigator.slice import ids
from navigator.sources.http import HttpClient, HttpError
from navigator.sources.urls import official_urls

ROOT = Path(__file__).resolve().parents[4]
API = "https://v3.openstates.org"
BULK = ROOT / "data" / "raw" / "openstates"
SESSIONS = ROOT / "data" / "processed" / "openstates_sessions.json"
SCHEMA_VERSION = "bill-json/1"
# The lower chamber's name where it isn't "House".
ASSEMBLY = {"CA", "NV", "NY", "WI", "NJ"}
PER_PAGE = 20  # the API's largest page
FIRST_WINDOW_DAYS = 7  # a state's first nightly run looks back this far
SPECIAL = re.compile(r"\b(?:special|extraordinary)\b", re.I)
CREDIT = "Data from Open States (openstates.org), a Plural project"
# Draft requests, not bills: Montana's "LC 1224" becomes an HB or SB when introduced (and would
# duplicate it); they almost never have text.
DRAFT_TYPES = {"lc"}


class OpenStatesError(RuntimeError):
    pass


class RateLimited(LS.BudgetExceeded):
    """The API refused a request (HTTP 429): stop like a spent budget."""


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
        try:
            return self.http.get(f"{API}{path}", params=params, headers={"X-API-KEY": self._key}).json()
        except HttpError as exc:
            if "HTTP 429" in str(exc):  # the key's daily limit: the run stops here and resumes tomorrow
                raise RateLimited(str(exc)) from None
            raise

    def sessions(self, st: str) -> list[dict]:
        """The state's legislative sessions: [{identifier, name, start_date, end_date, classification}]."""
        j = self.get(f"/jurisdictions/{jurisdiction_id(st)}", include="legislative_sessions")
        return j.get("legislative_sessions") or []

    def updated_bills(self, st: str, session: str, since: str, page: int) -> dict:
        """One page of the session's bills updated since `since`, oldest change first."""
        return self.get("/bills", jurisdiction=jurisdiction_id(st), session=session, updated_since=since[:19],
                        sort="updated_asc", per_page=PER_PAGE, page=page, include=["versions"])


def jurisdiction_id(st: str) -> str:
    kind = "district" if st.upper() == "DC" else "state"
    return f"ocd-jurisdiction/country:us/{kind}:{st.lower()}/government"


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


def session_label(state: State, st: str, sessions: list[dict], identifier: str) -> str:
    """The label bills of this session use: one state.db has that overlaps the session's years (the
    most years in common, then the narrowest), else the session's own years."""
    label = session_years(sessions, identifier)
    y1, y2 = (int(y) for y in label.split("-"))

    def overlap(known: str) -> tuple[int, int]:
        m = re.fullmatch(r"(\d{4})-(\d{4})", known)
        if not m:
            return (0, 0)
        a, b = int(m[1]), int(m[2])
        return (min(b, y2) - max(a, y1) + 1, a - b)

    best = max(sorted(state.session_labels(st)), key=overlap, default=None)
    return best if best and overlap(best)[0] > 0 else label


def sessions_for(client: OpenStatesClient, st: str, path: Path = SESSIONS) -> list[dict]:
    """The state's sessions, from the cache file or (once) the API."""
    cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if st not in cache:
        cache[st] = client.sessions(st)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
    return cache[st]


def current_session(sessions: list[dict], today: date) -> dict | None:
    """The newest regular session that has started (2027's isn't current in 2026; specials are short
    and their bills are numbered apart). Not every state marks a special session's classification,
    so its name is read too ("2026 Special Session")."""
    started = [s for s in sessions if s.get("start_date") and s["start_date"][:10] <= today.isoformat()
               and s.get("classification") != "special" and not SPECIAL.search(s.get("name") or "")]
    return max(started, key=lambda s: s["start_date"], default=None)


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
                 sessions_path: Path = SESSIONS, terms: list[str] | None = None, store=None) -> None:
        self.client, self.state = client, client.state
        self.store = store or RecordStore()
        self.states = [s.upper() for s in states]
        self.root, self.sessions_path = root, sessions_path
        self.pattern = screen_pattern(terms if terms is not None else LS.search_terms())
        self.bills: dict[str, tuple[dict, Path]] = {}  # bill key -> (bulk bill, its file)
        self.stats: dict[str, dict] = {}                # state -> counts, for the run report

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
            label = session_label(self.state, st, sessions_for(self.client, st, self.sessions_path), f.parent.name)
            s = {"file": f.name, "session": label, "bills": len(bills), "drafts": 0, "no_text": 0, "screened_out": 0,
                 "candidates": 0, "matched_legiscan": 0, "replaced_legiscan": 0, "unparsed_number": 0}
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
                if known and known.get("source") == "legiscan":
                    saved = self.store.load(key)
                    if saved is None or saved.get("sections"):  # LegiScan's record stays; ids are linked
                        self.state.map_id(self.name, b["id"], key)
                        s["matched_legiscan"] += 1
                        continue
                    s["replaced_legiscan"] += 1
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


# Nightly ------------------------------------------------------------------------------------

def apply_status(rec: dict, b: dict) -> bool:
    """Bring a saved record up to the API's latest action. True if it changed: only a newer date
    counts, because LegiScan and Open States word the same action differently."""
    when = (b.get("latest_action_date") or "")[:10]
    if not when or when <= ((rec.get("latest_action") or {}).get("date") or "")[:10]:
        return False
    rec["latest_action"] = {"date": when, "text": b.get("latest_action_description") or ""}
    rec["status_date"] = when
    rec.setdefault("source", {})["status_update"] = {"name": "openstates", "openstates_id": b.get("id", ""),
                                                     "retrieved_at": utc_now()}
    return True


def newer_version(rec: dict, b: dict) -> bool:
    """The API lists a version dated after the one whose text the record carries."""
    have = ((rec.get("versions") or [{}])[-1].get("date") or "")[:10]
    dates = [(v.get("date") or "")[:10] for v in b.get("versions") or []]
    return bool(have) and any(d > have for d in dates)


def update_states(client: OpenStatesClient, store, graph, states: list[str], terms: list[str] | None = None,
                  today: date | None = None, dry_run: bool = False, sessions_path: Path = SESSIONS) -> dict:
    """One nightly pass (see the module docstring). `graph` has upsert_bill and export; dry_run
    reads the API and reports, and changes no record, graph, note or cursor."""
    state = client.state
    today = today or datetime.now(timezone.utc).date()
    pattern = screen_pattern(terms if terms is not None else LS.search_terms())
    out = {"states": {}, "requests": 0, "status_updated": 0, "needs_text": 0, "unchanged": 0, "untracked": 0,
           "graph_failures": [], "budget_reached": False, "rate_limited": False, "exported": None}
    started = utc_now()
    first = (today - timedelta(days=FIRST_WINDOW_DAYS)).isoformat() + "T00:00:00"
    try:
        for st in sorted(states, key=lambda x: state.cursor(f"openstates:{x}") or ""):  # never run first, then oldest
            sessions = sessions_for(client, st, sessions_path)
            sess = current_session(sessions, today)
            if sess is None:
                out["states"][st] = {"session": None}
                continue
            label = session_label(state, st, sessions, sess["identifier"])
            since = state.cursor(f"openstates:{st}") or first
            s = {"session": sess["identifier"], "since": since, "seen": 0, "status_updated": 0, "needs_text": 0, "done": False}
            out["states"][st] = s
            ok, page = True, 1
            while True:
                r = client.updated_bills(st, sess["identifier"], since, page)
                for b in r.get("results") or []:
                    s["seen"] += 1
                    ok = _update_bill(b, st, label, store, graph, state, pattern, out, s, dry_run) and ok
                    if ok and not dry_run and b.get("updated_at"):  # oldest first: everything before this is done
                        state.set_cursor(f"openstates:{st}", b["updated_at"])
                if page >= int((r.get("pagination") or {}).get("max_page") or 1):
                    break
                page += 1
            s["done"] = True
            if ok and not dry_run:  # a bill the graph refused is seen again next night
                state.set_cursor(f"openstates:{st}", started)
    except LS.BudgetExceeded as exc:  # the states left, and the one under way, carry on next night
        out["budget_reached"] = True
        out["rate_limited"] = isinstance(exc, RateLimited)
    out["requests"] = client.requests_this_run
    if out["status_updated"] and not dry_run:
        out["exported"] = graph.export()
    return out


def _update_bill(b: dict, st: str, label: str, store, graph, state: State, pattern, out: dict, s: dict, dry_run: bool) -> bool:
    try:
        btype, number = LS._number(b["identifier"])
    except ValueError:
        return True
    if btype in DRAFT_TYPES:
        return True
    key = ids.bill_id(f"us-{st.lower()}", label, btype, number)
    rec = store.load(key)
    if rec is None:
        if state.bill(key) is None and pattern.search(b.get("title") or ""):  # new, and its title has an AI term
            _note(state, key, "new bill", b, out, s, dry_run)
        else:
            out["untracked"] += 1
        return True
    if newer_version(rec, b):
        _note(state, key, "new version", b, out, s, dry_run)
    if not apply_status(rec, b):
        out["unchanged"] += 1
        return True
    out["status_updated"] += 1
    s["status_updated"] += 1
    if dry_run or not rec.get("sections"):  # a bill with no AI sections isn't in the graph
        if not dry_run:
            store.save(rec)
        return True
    r = graph.upsert_bill(rec)
    if not r.ok:
        out["graph_failures"].append({"bill": key, "reason": r.reason})
        return False
    store.save(rec)
    return True


def _note(state: State, key: str, reason: str, b: dict, out: dict, s: dict, dry_run: bool) -> None:
    out["needs_text"] += 1
    s["needs_text"] += 1
    if not dry_run:
        state.note_needs_text(key, reason, b.get("id", ""))
