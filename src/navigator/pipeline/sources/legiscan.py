"""LegiScan source (state bills). CONNECTION ONLY: the pipeline does not ingest states yet.

API only (api.legiscan.com); legiscan.com pages are never scraped. Data is CC BY 4.0 and every
record credits LegiScan in its `source`. The key comes from LEGISCAN_API_KEY (.env).

Budget: every query is counted in state.db (api_usage, per month) before it is sent, and the
client refuses to send one once the month's count reaches config/pipeline.yaml's
legiscan.monthly_budget (default 8000, well under the free tier's 30,000).

Strategy for one state (current session):
  1. getSearchRaw for the strongest vocabulary terms (data/vocabulary.md, Strong), grouped with
     OR: about 5 queries -> candidate bill_ids
  2. getMasterListRaw: every bill in the session with its change_hash (1 query)
  3. candidates in the master list whose change_hash differs from state.db -> changes()
  4. fetch: getBill (1 query) and getBillText for the newest text (1 query); the document is
     base64, decoded in memory (HTML or PDF), and split into SECTION / SEC. n sections.

Dry run (prints candidates and the query count; writes nothing to the graph):
    python -m navigator.pipeline.sources.legiscan --state CA --limit 3
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
from pathlib import Path

import yaml
from dotenv import load_dotenv

from navigator.pipeline.sources.base import Change, OutOfScope, Source, sha256
from navigator.pipeline.state import State, utc_now
from navigator.slice import ids
from navigator.slice.matcher import parse_vocabulary_md
from navigator.sources.http import HttpClient
from navigator.sources.urls import official_urls

ROOT = Path(__file__).resolve().parents[4]
BASE_URL = "https://api.legiscan.com/"
CONFIG = ROOT / "config" / "pipeline.yaml"
SCHEMA_VERSION = "bill-json/1"
CHAMBERS = {"A": "Assembly", "S": "Senate", "H": "House"}


class BudgetExceeded(RuntimeError):
    pass


class LegiScanError(RuntimeError):
    pass


def load_api_key() -> str:
    load_dotenv(ROOT / ".env")
    key = (os.getenv("LEGISCAN_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("Set LEGISCAN_API_KEY in .env.")
    return key


def config() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["legiscan"]


class LegiScanClient:
    """One method per API operation. Each call is one counted query."""

    def __init__(self, api_key: str, state: State, http: HttpClient | None = None, budget: int | None = None,
                 base_url: str = BASE_URL) -> None:
        self._key = api_key
        self.state = state
        self.http = http or HttpClient()
        self.budget = budget if budget is not None else int(config()["monthly_budget"])
        self.base_url = base_url
        self.queries_this_run = 0

    def __repr__(self) -> str:
        return "LegiScanClient()"  # keep the key out of reprs

    def _call(self, op: str, **params) -> dict:
        used = self.state.queries("legiscan")
        if used >= self.budget:
            raise BudgetExceeded(f"LegiScan budget reached: {used} of {self.budget} queries this month")
        self.state.count_queries("legiscan")  # counted before sending: a failed query still costs one
        self.queries_this_run += 1
        data = self.http.get(self.base_url, params={"key": self._key, "op": op, **params}).json()
        if data.get("status") != "OK":
            raise LegiScanError(f"{op}: {(data.get('alert') or {}).get('message', data.get('status'))}")
        return data

    def search_raw(self, query: str, state: str, year: int = 2, page: int = 1) -> dict:
        """year 2 = the current session. Returns {"summary", "results": [{bill_id, change_hash, relevance}]}."""
        return self._call("getSearchRaw", state=state, query=query, year=year, page=page)["searchresult"]

    def master_list_raw(self, state: str) -> dict:
        """The current session's bills: {"session": {...}, "<n>": {bill_id, number, change_hash}, ...}."""
        return self._call("getMasterListRaw", state=state)["masterlist"]

    def bill(self, bill_id: int) -> dict:
        return self._call("getBill", id=bill_id)["bill"]

    def bill_text(self, doc_id: int) -> dict:
        return self._call("getBillText", id=doc_id)["text"]

    def dataset_list(self, state: str | None = None) -> list[dict]:
        """Every bulk dataset (one per state session); all states in one query when state is None."""
        return self._call("getDatasetList", **({"state": state} if state else {}))["datasetlist"]

    def dataset_bills(self, session_id: int, access_key: str, keep=None) -> dict[int, dict]:
        """One session's bills from its bulk dataset (a base64 ZIP, read in memory and discarded):
        bill_id -> bill JSON, for the bill_ids `keep` accepts (all when keep is None). The dataset
        has no bill texts; those come from getBillText."""
        import zipfile
        ds = self._call("getDataset", id=session_id, access_key=access_key)["dataset"]
        out: dict[int, dict] = {}
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(ds["zip"]))) as z:
            for name in z.namelist():
                if "/bill/" not in name or not name.endswith(".json"):
                    continue
                b = json.loads(z.read(name))["bill"]
                if keep is None or keep(int(b["bill_id"])):
                    out[int(b["bill_id"])] = b
        return out


# Text ---------------------------------------------------------------------------------------

def decode_text(doc: dict) -> str:
    """A getBillText document as plain text: base64, then HTML or PDF."""
    raw = base64.b64decode(doc["doc"])
    mime = (doc.get("mime") or "").lower()
    if "html" in mime or raw.lstrip()[:1] == b"<":
        return html_text(raw)
    if "pdf" in mime or raw[:4] == b"%PDF":
        from pypdf import PdfReader
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
    raise LegiScanError(f"unsupported text format: {mime or 'unknown'}")


BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "pre", "blockquote"}


META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.I)
BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


def html_charset(raw: bytes) -> str | None:
    """The charset the document declares: a byte-order mark, or <meta charset> / http-equiv
    Content-Type in its head. (getBillText returns the document alone, with no HTTP headers.)"""
    for bom, enc in BOMS:
        if raw.startswith(bom):
            return enc
    m = META_CHARSET.search(raw[:4096])
    if m:
        import codecs
        try:
            return codecs.lookup(m.group(1).decode("ascii")).name
        except LookupError:
            return None
    return None


def decode_html(raw: bytes) -> str:
    """HTML bytes as text: the declared charset, else UTF-8, else Windows-1252 (UTF-8 fails on
    nearly any non-UTF-8 text, so the fallback can't misread a UTF-8 page)."""
    declared = html_charset(raw)
    for enc in ([declared] if declared else []) + ["utf-8"]:
        try:
            return raw.decode(enc).lstrip("\ufeff")
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", errors="replace")


def html_text(raw: bytes) -> str:
    """Visible text of an HTML document, with a line break after each block element. The bytes are
    decoded first (html_charset): given bytes with no declared charset, as California's pages are,
    lxml assumes Latin-1 and an apostrophe comes out as three characters."""
    import lxml.html
    root = lxml.html.document_fromstring(decode_html(raw))
    for bad in root.xpath("//script|//style"):
        bad.drop_tree()
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.lower() in BLOCK_TAGS:
            el.tail = "\n" + (el.tail or "")
    text = root.text_content().replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


# A section heading at the start of a line, in any case: "SECTION 1.", "Section 5.", "Sec. 2-102.",
# "§ 5.", "NEW SECTION. Sec. 1." (Washington). The number ends in a period followed by text, so a
# reference ("Section 5 of chapter") isn't one. Minnesota's page headers ("1Section 1." after the
# zero-width spaces go) don't start the line with the keyword, so they aren't either.
SECTION_START = re.compile(r"(?mi)^[ \t]*(?:NEW SECTION\.[ \t]+)?(?:SECTION|SEC\.|§)[ \t]*(\d+(?:[.-]\d+)*[a-z]?)\.(?=\s+\S)")
# New Jersey and Virginia number their sections "1. That § 9.1-101 ...", "2. (New section) ...".
NUMBERED_START = re.compile(r"(?m)^[ \t]*(\d+)\.[ \t]+(?=\S)")
NUMBERED_STATES = {"US-NJ", "US-VA"}
LINE_NUMBER = re.compile(r"(?m)^[ \t]*\d+(?:\.\d+)?[ \t]+")  # "4 ", " 13 ", "1.8 " (Minnesota)


def normalize_text(text: str) -> str:
    """Drop zero-width spaces, and the printed line numbers that Illinois, New York and Minnesota
    put at the start of every line (they split phrases: "artificial\n6 intelligence"). Numbers
    are stripped only when most lines carry one, so a numbered list isn't touched."""
    text = text.replace("\u200b", "")
    lines = [l for l in text.splitlines() if l.strip()]
    if lines and sum(1 for l in lines if LINE_NUMBER.match(l)) >= 0.6 * len(lines):
        text = LINE_NUMBER.sub("", text)
    return text


def split_sections(text: str, jurisdiction: str = "") -> list[dict]:
    """State bill text -> sections at each heading (SECTION_START, and numbered sections in
    NUMBERED_STATES); the text before the first one (title, digest) is the first part, labeled
    "Preamble". A text with no heading at all (a resolution) is one part, "Text": it is the
    operative text, not a digest. Offsets are into `text`."""
    starts = [(m.start(), m.group(1)) for m in SECTION_START.finditer(text)]
    if not starts and jurisdiction in NUMBERED_STATES:
        starts = [(m.start(), m.group(1)) for m in NUMBERED_START.finditer(text)]
    out = []
    if not starts:
        return [{"label": "Text", "start": 0, "end": len(text)}] if text.strip() else []
    if starts[0][0] > 0:
        end = starts[0][0]
        if text[:end].strip():
            out.append({"label": "Preamble", "start": 0, "end": end})
    for i, (s, n) in enumerate(starts):
        out.append({"label": f"Sec. {n}", "start": s, "end": starts[i + 1][0] if i + 1 < len(starts) else len(text)})
    return out


# Search terms -------------------------------------------------------------------------------

def search_terms(vocabulary: Path = ROOT / "data" / "vocabulary.md", skip=None) -> list[str]:
    """The Strong terms no shorter Strong term already covers (word-level containment)."""
    skip = set(skip if skip is not None else config().get("skip_terms", []))
    strong = sorted({c.label for c in parse_vocabulary_md(vocabulary) if c.signal == "Strong"} - skip,
                    key=lambda t: (len(t), t.lower()))  # deterministic: same queries in every process
    kept: list[str] = []
    for t in strong:
        if not any(re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", t, re.I) for k in kept):
            kept.append(t)
    return kept


def search_queries(terms: list[str], per_query: int) -> list[str]:
    return [" OR ".join(f'"{t}"' for t in terms[i:i + per_query]) for i in range(0, len(terms), per_query)]


# The source ---------------------------------------------------------------------------------

def _number(bill_number: str) -> tuple[str, int]:
    """("ab", 1018) from "AB1018"; the type is everything before the final run of digits, so DC's
    "PR26-0078" is ("pr26", 78) and "HB 1" is ("hb", 1)."""
    m = re.fullmatch(r"\s*([A-Za-z][A-Za-z0-9 .-]*?)[\s.-]*(\d+)\s*", bill_number)
    if not m:
        raise ValueError(f"unrecognized bill number: {bill_number}")
    return re.sub(r"[^a-z0-9]", "", m.group(1).lower()), int(m.group(2))


class LegiScanSource(Source):
    name = "legiscan"

    def __init__(self, client: LegiScanClient, state_code: str, queries: list[str] | None = None) -> None:
        self.client, self.state_code = client, state_code.upper()
        cfg = config()
        self.queries = queries if queries is not None else search_queries(search_terms(), int(cfg["terms_per_query"]))
        self.credit, self.license = cfg["credit"], cfg["license"]
        self.bill_ids: dict[str, int] = {}  # bill_key -> LegiScan bill_id, from the master list
        self.session_label = ""
        self.candidates_seen = 0

    def key(self, bill_number: str) -> str:
        btype, number = _number(bill_number)
        return ids.bill_id(f"us-{self.state_code.lower()}", self.session_label, btype, number)

    def changes(self, since: str | None) -> list[Change]:
        """Candidates (search) in the current session (master list); `since` is unused: LegiScan
        says what changed through change_hash, which the caller compares with state.db."""
        candidates: set[int] = set()
        for q in self.queries:
            page = 1
            while True:
                r = self.client.search_raw(q, self.state_code, page=page)
                candidates |= {int(x["bill_id"]) for x in r.get("results", [])}
                summary = r.get("summary") or {}
                if int(summary.get("page_current", 1)) >= int(summary.get("page_total", 1)):
                    break
                page += 1
        self.candidates_seen = len(candidates)
        master = self.client.master_list_raw(self.state_code)
        sess = master.get("session") or {}
        self.session_label = f"{sess.get('year_start')}-{sess.get('year_end')}"
        out = []
        for k, b in master.items():
            if k == "session" or int(b.get("bill_id", 0)) not in candidates:
                continue
            key = self.key(b["number"])
            self.bill_ids[key] = int(b["bill_id"])
            out.append({"bill_key": key, "change_token": b.get("change_hash"), "version_hint": None})
        return sorted(out, key=lambda c: c["bill_key"])

    def fetch(self, bill_key: str) -> dict:
        if bill_key not in self.bill_ids:
            raise LookupError(f"{bill_key}: not in the current master list (run changes() first)")
        b = self.client.bill(self.bill_ids[bill_key])
        return build_record(self.client, b, bill_key, self.credit, self.license)


def bill_key_for(b: dict) -> str:
    """us-ca/2025-2026/ab/1018; a special session gets its own session label (bill numbers restart)."""
    btype, number = _number(b["bill_number"])
    sess = b.get("session") or {}
    label = f"{sess.get('year_start')}-{sess.get('year_end')}"
    if sess.get("special"):
        label += f"-special-{sess.get('session_id')}"
    return ids.bill_id(f"us-{b['state'].lower()}", label, btype, number)


def sections_of(text: str, bill_key: str, jurisdiction: str, doc_id: int) -> list[dict]:
    """A normalized bill text as record sections (split_sections), with stable section ids."""
    parts = split_sections(text, jurisdiction)
    node_ids = ids.section_ids(bill_key, [(k, p["label"]) for k, p in enumerate(parts)])
    sections = []
    for k, p in enumerate(parts):
        body = text[p["start"]:p["end"]].strip()
        sections.append({"id": node_ids[k], "source_ref": f"legiscan:doc/{doc_id}#{k}", "label": p["label"],
                         "heading": "", "section_index": k, "chars": len(body), "text": body,
                         "text_sha256": sha256(body)})
    return sections


def build_record(client: LegiScanClient, b: dict, bill_key: str, credit: str, license: str) -> dict:
    """A bill record from LegiScan bill JSON (getBill or a bulk dataset) and its newest text
    (getBillText: one query), in the shape data/bills/*.json uses."""
    texts = sorted(b.get("texts") or [], key=lambda t: (t.get("date") or "", int(t.get("doc_id", 0))))
    if not texts:
        raise LookupError(f"{bill_key}: no text published yet")
    latest = texts[-1]
    doc = client.bill_text(int(latest["doc_id"]))
    text = normalize_text(decode_text(doc))
    retrieved = utc_now()
    content_hash = "sha256:" + sha256(text)
    btype, number = _number(b["bill_number"])
    session = bill_key.split("/")[1]
    jurisdiction = f"US-{b['state']}"
    history = b.get("history") or []
    official = official_urls(jurisdiction, session, btype, number) or {}
    versions = [{"version": (t.get("type") or "text").lower(), "version_id": ids.version_id(bill_key, str(t["doc_id"])),
                 "date": t.get("date") or "", "source_url": t.get("state_link") or t.get("url") or "",
                 "content_hash": content_hash if t is latest else None, "doc_id": int(t["doc_id"]),
                 "mime": t.get("mime", "")} for t in texts]
    sections = sections_of(text, bill_key, f"US-{b['state']}", int(latest["doc_id"]))
    return {
        "schema_version": SCHEMA_VERSION, "id": bill_key, "jurisdiction": jurisdiction, "session": session,
        "chamber": CHAMBERS.get(b.get("body", ""), b.get("body", "")), "bill_type": btype,
        "bill_type_label": btype, "number": number, "version": versions[-1]["version"],
        "version_id": versions[-1]["version_id"], "bill": b.get("bill_number", ""),
        "title": b.get("title", ""), "description": b.get("description", ""),
        "introduced_date": history[0]["date"] if history else (texts[0].get("date") or ""),
        "latest_action": {"date": history[-1]["date"], "text": history[-1]["action"]} if history else {"date": "", "text": ""},
        "status": b.get("status"), "status_date": b.get("status_date", ""),
        "sponsors": [s.get("name", "") for s in b.get("sponsors") or []],
        "cosponsor_count": max(0, len(b.get("sponsors") or []) - 1),
        "committees": [c.get("name", "") for c in (b.get("referrals") or [])] or
                      ([b["committee"]["name"]] if isinstance(b.get("committee"), dict) and b["committee"].get("name") else []),
        "companions": [],
        # LegiScan's "Same As" relation (sasts): the same bill in the other chamber, same session.
        "companion_ids": sorted({_sibling_key(bill_key, x["sast_bill_number"]) for x in b.get("sasts") or []
                                 if x.get("type") == "Same As" and x.get("sast_bill_number")} - {None}),
        # Official links are built, never requested: the resolver where one exists, else LegiScan's state_link.
        "urls": {"official": official.get("page", "") or b.get("state_link", ""), "official_text": official.get("text", "")
                 or latest.get("state_link", ""), "legiscan": b.get("url", ""), "state_link": b.get("state_link", "")},
        "source": {"name": "legiscan", "credit": credit, "license": license,
                   "bill_text": f"LegiScan getBillText doc_id {latest['doc_id']}", "bill_id": int(b["bill_id"]),
                   "change_hash": b.get("change_hash"), "retrieved_at": retrieved, "content_hash": content_hash},
        "versions": versions,
        "sections": sections,
    }


def _sibling_key(bill_key: str, bill_number: str) -> str | None:
    """The key of another bill in the same state and session ("SB 123" next to us-ca/2025-2026/ab/7)."""
    try:
        btype, number = _number(bill_number)
    except ValueError:
        return None
    prefix, session = bill_key.split("/")[:2]
    return ids.bill_id(prefix, session, btype, number)


class LegiScanStates(Source):
    """All configured states at once (config/pipeline.yaml legiscan.states).

    changes(): the grouped full-text searches across every state (state=ALL, ~6 queries) give
    the candidates and their change_hash. A candidate already mapped (state.db source_ids) keeps
    its bill key, so an unchanged change_hash is skipped with no further query.
      first load (no cursor yet): getDatasetList (1 query) and getDataset per current session give
        every candidate's bill JSON, so fetching costs only getBillText (1 query per bill)
      nightly: a new candidate costs getBill (to learn its state) plus getBillText
    """

    name = "legiscan"

    def __init__(self, client: LegiScanClient, states: list[str], queries: list[str] | None = None,
                 bulk: bool | None = None) -> None:
        self.client, self.state = client, client.state
        self.states = {s.upper() for s in states}
        cfg = config()
        self.queries = queries if queries is not None else search_queries(search_terms(), int(cfg["terms_per_query"]))
        self.credit, self.license, self.bulk = cfg["credit"], cfg["license"], bulk
        self.bills: dict[int, dict] = {}       # bill_id -> bill JSON (from datasets)
        self.pending: dict[str, int] = {}      # bill key (or "legiscan/<bill_id>") -> bill_id
        self.candidates_seen = 0
        self.datasets_loaded = 0

    def search_all(self) -> dict[int, str]:
        out: dict[int, str] = {}
        for q in self.queries:
            page = 1
            while True:
                r = self.client.search_raw(q, "ALL", page=page)
                for x in r.get("results", []):
                    out[int(x["bill_id"])] = x.get("change_hash")
                summary = r.get("summary") or {}
                if int(summary.get("page_current", 1)) >= int(summary.get("page_total", 1)):
                    break
                page += 1
        return out

    def load_datasets(self, wanted: set[int]) -> None:
        for d in self.client.dataset_list():
            if d.get("prior") or STATE_CODES.get(int(d["state_id"])) not in self.states:
                continue  # only the current sessions of configured states
            self.bills.update(self.client.dataset_bills(int(d["session_id"]), d["access_key"], keep=wanted.__contains__))
            self.datasets_loaded += 1

    def changes(self, since: str | None) -> list[Change]:
        candidates = self.search_all()
        self.candidates_seen = len(candidates)
        unknown = {bid for bid in candidates if self.state.key_for(self.name, bid) is None}
        bulk = self.bulk if self.bulk is not None else since is None
        if bulk and unknown:
            self.load_datasets(unknown)
        out = []
        for bid, change_hash in sorted(candidates.items()):
            key = self.state.key_for(self.name, bid)
            if key is None and bid in self.bills:
                try:
                    key = bill_key_for(self.bills[bid])
                except ValueError:
                    key = None  # reported as a fetch failure for this bill only
            if key is None:
                key = f"legiscan/{bid}"  # nightly: getBill tells which state it belongs to
            self.pending[key] = bid
            out.append({"bill_key": key, "change_token": change_hash, "version_hint": None})
        return out

    def fetch(self, bill_key: str) -> dict:
        bid = self.pending.get(bill_key) or int(self.state.id_for(self.name, bill_key) or 0)
        b = self.bills.get(bid)
        if b is None:
            if bill_key.startswith("legiscan/") and self.bulk is not False and self.datasets_loaded:
                raise OutOfScope(f"bill_id {bid}: not in a configured state's current session")
            b = self.client.bill(bid)
        if b.get("state", "").upper() not in self.states:
            raise OutOfScope(f"bill_id {bid}: {b.get('state')} is not a configured state")
        key = bill_key_for(b)
        rec = build_record(self.client, b, key, self.credit, self.license)
        self.state.map_id(self.name, bid, key)
        return rec

    @staticmethod
    def saved_token(rec: dict) -> str | None:
        return (rec.get("source") or {}).get("change_hash")  # the listing's change_token is this hash


# LegiScan state_id -> postal code (state_id 52 is the U.S. Congress, which comes from GovInfo).
STATE_CODES = dict(enumerate(["AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
                              "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
                              "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
                              "VA", "WA", "WV", "WI", "WY", "DC"], start=1))
ALL_STATES = sorted(STATE_CODES.values())


# Dry run ------------------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LegiScan dry run: candidates and query count; writes nothing to the graph.")
    ap.add_argument("--state", required=True, help="two-letter state code, e.g. CA")
    ap.add_argument("--limit", type=int, default=3, help="bills to fetch (default 3)")
    ap.add_argument("--state-db", type=Path, default=None, help="pipeline state (default data/pipeline/state.db)")
    args = ap.parse_args(argv)
    with State(args.state_db or ROOT / "data" / "pipeline" / "state.db") as st:
        client = LegiScanClient(load_api_key(), st, HttpClient(delay=1.0, max_retries=2))
        src = LegiScanSource(client, args.state)
        print(f"{len(src.queries)} search queries over {len(search_terms())} Strong terms; budget "
              f"{client.budget}/month, used {st.queries('legiscan')} so far")
        changes = src.changes(None)
        moved = [c for c in changes if not st.unchanged(c["bill_key"], c["change_token"])]
        print(f"Session {src.session_label}: {src.candidates_seen} search candidates, {len(changes)} in the current "
              f"master list, {len(moved)} with a change_hash not yet seen")
        for c in moved[: args.limit]:
            rec = src.fetch(c["bill_key"])
            v = rec["versions"][-1]
            print(f"  {rec['bill']:<8} {rec['title'][:70]:<70} | {len(rec['versions'])} version(s), latest {v['version']} "
                  f"{v['date']} ({v['mime']}), {len(rec['sections'])} sections, {sum(s['chars'] for s in rec['sections'])} chars")
        print(f"LegiScan queries this run: {client.queries_this_run}; this month: {st.queries('legiscan')} of {client.budget}")
        print("Dry run: nothing written to the graph or data/bills; bills not marked seen.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
