"""Re-split stored LegiScan state bills whose text was saved as one block (source "refetch").

The first all-state load (2026-11-01) ran an older section splitter: in New York, New Jersey,
Minnesota and many other states, a bill's whole text came out as one part labeled "Preamble",
which the pipeline drops as a digest (legiscan.exclude_sections). Those bills were saved with no
AI sections, so they never reached the graph. The splitter has since been fixed, but the bill
text isn't kept, so the bills have to be fetched again.

  changes()   every saved LegiScan state record with no AI sections and at most one section.
              The change token is "resplit:<change_hash>", so a bill is re-split once; a bill
              whose text really is one block is skipped on later runs.
  fetch()     the record's latest text (getBillText, 1 query; cached in data/raw/legiscan/texts/
              by doc_id, so a rerun costs nothing), normalized and split with today's rules; the
              metadata comes from the saved record (no getBill).

After a run, restore_tokens() puts each re-split bill's LegiScan change_hash back as its token in
state.db, so the nightly LegiScan check sees it as unchanged.

    python -m navigator.pipeline run --sources refetch --until-done
"""

from __future__ import annotations

import json
from pathlib import Path

from navigator.pipeline.sources import legiscan as L
from navigator.pipeline.sources.base import Change, Source, sha256
from navigator.pipeline.state import State, utc_now
from navigator.pipeline.store import RecordStore

TEXT_CACHE = L.ROOT / "data" / "raw" / "legiscan" / "texts"
PREFIX = "resplit:"
# Fields the processor adds; dropped so the record looks like a fresh fetch.
PROCESSED_FIELDS = ("tier", "section_count", "summary", "pipeline", "torf")


def is_stale(rec: dict) -> bool:
    """A LegiScan state record that kept no AI sections and was stored as at most one section."""
    return ((rec.get("source") or {}).get("name") == "legiscan" and rec.get("jurisdiction") != "US-federal"
            and not rec.get("sections") and int(rec.get("section_count") or 0) <= 1)


def doc_id_of(rec: dict) -> int:
    """The doc_id of the text the record was built from ("LegiScan getBillText doc_id 3441301")."""
    return int(str(rec["source"]["bill_text"]).split()[-1])


class RefetchSource(Source):
    name = "refetch"

    def __init__(self, client: L.LegiScanClient | None, store: RecordStore | None = None,
                 cache: Path = TEXT_CACHE, states: list[str] | None = None) -> None:
        self.client, self.store, self.cache = client, store or RecordStore(), Path(cache)
        self.states = {s.upper() for s in states} if states else None
        self.keys: list[str] = []

    def changes(self, since: str | None) -> list[Change]:
        out = []
        for rec in self.store.all():
            if not is_stale(rec):
                continue
            if self.states and rec["jurisdiction"].removeprefix("US-") not in self.states:
                continue
            out.append({"bill_key": rec["id"], "change_token": PREFIX + str(rec["source"].get("change_hash")),
                        "version_hint": None})
        self.keys = [c["bill_key"] for c in out]
        return out

    def document(self, doc_id: int) -> dict:
        """The getBillText document, from the cache when it was fetched before."""
        path = self.cache / f"{doc_id}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        if self.client is None:
            raise LookupError(f"doc {doc_id}: not cached and no LegiScan client")
        doc = self.client.bill_text(doc_id)
        self.cache.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        tmp.replace(path)  # a doc_id's text never changes, so the cached copy is immutable
        return doc

    def fetch(self, bill_key: str) -> dict:
        saved = self.store.load(bill_key)
        if saved is None:
            raise LookupError(f"{bill_key}: no saved record")
        doc_id = doc_id_of(saved)
        doc = self.document(doc_id)
        text = L.normalize_text(L.decode_text(doc))
        if not text.strip():
            raise LookupError(f"{bill_key}: doc {doc_id} has no text")
        content_hash = "sha256:" + sha256(text)
        rec = {k: v for k, v in saved.items() if k not in PROCESSED_FIELDS}
        rec["sections"] = L.sections_of(text, bill_key, rec["jurisdiction"], doc_id)
        rec["source"] = {**saved["source"], "retrieved_at": utc_now(), "content_hash": content_hash}
        versions = [dict(v) for v in saved.get("versions") or []]
        latest = next((v for v in versions if int(v.get("doc_id") or 0) == doc_id), None)
        if latest is None:  # the saved list doesn't name the doc: keep the record's own version last
            latest = versions[-1] if versions else {"version": rec["version"], "version_id": rec["version_id"],
                                                    "date": "", "source_url": "", "doc_id": doc_id}
            versions = [v for v in versions if v is not latest]
            versions.append(latest)
        for v in versions:
            v["content_hash"] = content_hash if v is latest else None
        rec["versions"] = sorted(versions, key=lambda v: (v is latest, v.get("date") or ""))
        rec["version"], rec["version_id"] = latest["version"], latest["version_id"]
        return rec

    @staticmethod
    def saved_token(rec: dict) -> str | None:
        return None  # a saved record is never resumed under a refetch token unless the pipeline noted it


def restore_tokens(state: State, store: RecordStore | None = None) -> int:
    """Give every bill re-split under a "resplit:" token its LegiScan change_hash back (and source
    "legiscan"), so the nightly LegiScan check treats it as unchanged. Returns how many changed."""
    store = store or RecordStore()
    rows = state.db.execute("SELECT bill_key, change_token, content_hash FROM bills WHERE change_token LIKE ?",
                            (PREFIX + "%",)).fetchall()
    n = 0
    for key, token, content_hash in rows:
        rec = store.load(key)
        if rec is None:
            continue
        state.record_bill(key, "legiscan", token.removeprefix(PREFIX), content_hash)
        n += 1
    return n
