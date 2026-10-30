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
import os
import re
from pathlib import Path

import yaml
from dotenv import load_dotenv

from navigator.pipeline.sources.base import Change, Source, sha256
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


def html_text(raw: bytes) -> str:
    """Visible text of an HTML document, with a line break after each block element."""
    import lxml.html
    root = lxml.html.document_fromstring(raw)
    for bad in root.xpath("//script|//style"):
        bad.drop_tree()
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.lower() in BLOCK_TAGS:
            el.tail = "\n" + (el.tail or "")
    text = root.text_content().replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


SECTION_START = re.compile(r"(?m)^\s*(SECTION|SEC\.)\s+(\d+(?:\.\d+)*[a-z]?)\.?\s+")


def split_sections(text: str) -> list[dict]:
    """State bill text -> sections at each "SECTION 1." / "SEC. 2." line; the text before the first
    one (title, digest) is the first part, labeled "Preamble". Offsets are into `text`."""
    starts = [(m.start(), m.group(2)) for m in SECTION_START.finditer(text)]
    out = []
    if not starts or starts[0][0] > 0:
        end = starts[0][0] if starts else len(text)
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
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", bill_number.replace(" ", ""))
    if not m:
        raise ValueError(f"unrecognized bill number: {bill_number}")
    return m.group(1).lower(), int(m.group(2))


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
        texts = sorted(b.get("texts") or [], key=lambda t: (t.get("date") or "", int(t.get("doc_id", 0))))
        if not texts:
            raise LookupError(f"{bill_key}: no text published yet")
        latest = texts[-1]
        doc = self.client.bill_text(int(latest["doc_id"]))
        text = decode_text(doc)
        retrieved = utc_now()
        content_hash = "sha256:" + sha256(text)
        btype, number = _number(b["bill_number"])
        session = f"{(b.get('session') or {}).get('year_start')}-{(b.get('session') or {}).get('year_end')}"
        jurisdiction = f"US-{b.get('state', self.state_code)}"
        history = b.get("history") or []
        official = official_urls(jurisdiction, session, btype, number) or {}
        versions = [{"version": (t.get("type") or "text").lower(), "version_id": ids.version_id(bill_key, str(t["doc_id"])),
                     "date": t.get("date") or "", "source_url": t.get("state_link") or t.get("url") or "",
                     "content_hash": content_hash if t is latest else None, "doc_id": int(t["doc_id"]),
                     "mime": t.get("mime", "")} for t in texts]
        parts = split_sections(text)
        node_ids = ids.section_ids(bill_key, [(k, p["label"]) for k, p in enumerate(parts)])
        sections = []
        for k, p in enumerate(parts):
            body = text[p["start"]:p["end"]].strip()
            sections.append({"id": node_ids[k], "source_ref": f"legiscan:doc/{latest['doc_id']}#{k}", "label": p["label"],
                             "heading": "", "section_index": k, "chars": len(body), "text": body,
                             "text_sha256": sha256(body)})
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
            "urls": {"official": official.get("page", "") or b.get("state_link", ""), "official_text": official.get("text", ""),
                     "legiscan": b.get("url", ""), "state_link": b.get("state_link", "")},
            "source": {"name": "legiscan", "credit": self.credit, "license": self.license,
                       "bill_text": f"LegiScan getBillText doc_id {latest['doc_id']}", "bill_id": int(b["bill_id"]),
                       "change_hash": b.get("change_hash"), "retrieved_at": retrieved, "content_hash": content_hash},
            "versions": versions,
            "sections": sections,
        }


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
