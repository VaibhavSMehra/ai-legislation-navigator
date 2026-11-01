"""Ask a source what changed and fetch only the bills that did.

`collect` returns the changed records with their change tokens and record hashes; it does not
mark them seen. The caller marks a bill seen (`mark_seen`) only once everything downstream
(screening, classification, the graph) has handled it, so a bill that fails later is fetched
again next run.

Skip rules (idempotent re-runs):
  - the listing's change_token matches state.db: skipped without fetching
  - fetched, but its record hash (everything except retrieved_at) matches state.db: the token
    is updated and nothing else happens
  - fetched and processed by an earlier run that stopped before the graph had it (a crash, a
    stopped job): its saved record, if saved under the same change_token, is reused instead of
    fetched again ("resumed"); its sections are already queued, so the run carries on from there

The cursor (where the next "changed since" starts) moves to this run's start time only when the
run handled every change: no --limit cut-off and no failures. Otherwise the next run lists the
same window again and the bills already done skip on their tokens.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from navigator.pipeline.sources.base import OutOfScope, Source, record_hash, validate_record
from navigator.pipeline.state import State, utc_now

log = logging.getLogger(__name__)


@dataclass
class Fetched:
    record: dict
    change_token: str | None
    record_hash: str | None  # None for a resumed record saved before the pipeline noted it
    known: bool  # state.db had seen this bill before (a new version or status, not a new bill)


@dataclass
class Collection:
    source: str
    since: str | None
    started: str
    changes_seen: int = 0
    skipped: int = 0            # change_token matched: not fetched
    fetched: int = 0
    unchanged_content: int = 0  # fetched, record hash matched
    deferred: int = 0           # not reached because of --limit
    out_of_scope: int = 0       # a search hit outside the source's scope (e.g. another state): skipped from now on
    failures: list[dict] = field(default_factory=list)
    changed: list[Fetched] = field(default_factory=list)
    resumed: list[Fetched] = field(default_factory=list)  # saved, already processed records: not fetched

    def summary(self) -> dict:
        return {"source": self.source, "since": self.since, "changes_seen": self.changes_seen,
                "skipped": self.skipped, "fetched": self.fetched, "unchanged_content": self.unchanged_content,
                "changed": len(self.changed), "resumed": len(self.resumed), "deferred": self.deferred,
                "out_of_scope": self.out_of_scope, "failures": self.failures}


def saved_token(source: Source, rec: dict) -> str | None:
    """The change token a saved record was fetched under: the pipeline's note, or for records saved
    before it kept one, what the source reads from the record. A run clears the note when the graph
    rejects the bill, so that bill is fetched again rather than resumed."""
    pipe = rec.get("pipeline") or {}
    return pipe["change_token"] if "change_token" in pipe else source.saved_token(rec)


def collect(source: Source, state: State, since: str | None = None, limit: int | None = None,
            store=None) -> Collection:
    started = utc_now()
    since = since or state.cursor(source.name)
    out = Collection(source.name, since, started)
    changes = source.changes(since)
    out.changes_seen = len(changes)
    for ch in changes:
        key, token = ch["bill_key"], ch["change_token"]
        if state.unchanged(key, token):
            out.skipped += 1
            continue
        saved = store.load(key) if store is not None and token is not None else None
        if saved is not None and saved_token(source, saved) == token:
            pipe = saved.get("pipeline") or {}
            out.resumed.append(Fetched(saved, token, pipe.get("fetch_hash"), known=False))
            continue
        if limit is not None and out.fetched >= limit:
            out.deferred += 1
            continue
        try:
            rec = source.fetch(key)
        except OutOfScope:
            out.out_of_scope += 1
            state.record_bill(key, source.name, token, None)  # remembered, so the next run skips it at once
            continue
        except Exception as exc:  # noqa: BLE001 - one bad bill must not stop the run
            log.warning("%s: fetch failed: %s", key, exc)
            out.failures.append({"bill_key": key, "stage": "fetch", "error": f"{type(exc).__name__}: {exc}"})
            continue
        out.fetched += 1
        if problems := validate_record(rec):
            out.failures.append({"bill_key": key, "stage": "validate", "error": "; ".join(problems)})
            continue
        h = record_hash(rec)
        stored = state.bill(key)
        if stored and stored["content_hash"] == h:
            out.unchanged_content += 1
            state.record_bill(key, source.name, token, h)  # same bill, new listing token
            continue
        out.changed.append(Fetched(rec, token, h, known=stored is not None))
    return out


def mark_seen(state: State, source: str, f: Fetched) -> None:
    state.record_bill(f.record["id"], source, f.change_token, f.record_hash)


def finish(state: State, c: Collection) -> bool:
    """Advance the cursor if the run handled every change. Returns whether it did."""
    if c.deferred or c.failures:
        return False
    state.set_cursor(c.source, c.started)
    return True
