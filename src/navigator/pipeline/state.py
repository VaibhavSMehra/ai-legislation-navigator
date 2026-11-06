"""Pipeline state in SQLite (data/pipeline/state.db, gitignored).

  cursors    source -> last_run_utc: where the next "what changed since" question starts
  bills      bill_key -> source, change_token, content_hash, last_seen_utc: a bill whose token
             and hash both match what is stored is skipped (idempotent re-runs)
  queue      unit_id -> bill_key, text_sha256, status, attempts: AI sections waiting for the
             classifier. Re-enqueueing the same text is a no-op; new text resets it to pending
  runs       one row per run: started, finished, summary (JSON)
  api_usage  (source, month) -> queries: counted per call, so a monthly budget can be enforced
  source_ids (source, external_id) -> bill_key: a source's own bill ID (LegiScan bill_id) mapped to
             ours, so a nightly search result is recognized without a query

All timestamps are UTC ISO 8601 strings. Every write commits immediately, so a run that is
stopped half way leaves a consistent state and the next run resumes from it.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / "data" / "pipeline" / "state.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS cursors (
    source       TEXT PRIMARY KEY,
    last_run_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bills (
    bill_key      TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    change_token  TEXT,
    content_hash  TEXT,
    last_seen_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS queue (
    unit_id     TEXT PRIMARY KEY,
    bill_key    TEXT NOT NULL,
    text_sha256 TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    attempts    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS queue_status ON queue (status);
CREATE TABLE IF NOT EXISTS runs (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    started  TEXT NOT NULL,
    finished TEXT,
    summary  TEXT
);
CREATE TABLE IF NOT EXISTS source_ids (
    source      TEXT NOT NULL,
    external_id TEXT NOT NULL,
    bill_key    TEXT NOT NULL,
    PRIMARY KEY (source, external_id)
);
CREATE TABLE IF NOT EXISTS needs_text (
    bill_key TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    openstates_id TEXT,
    seen_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_usage (
    source  TEXT NOT NULL,
    month   TEXT NOT NULL,
    queries INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, month)
);
"""

QUEUE_STATUSES = ("pending", "done", "failed")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def month_of(ts: str | None = None) -> str:
    """'2026-10' for a UTC timestamp (default now)."""
    return (ts or utc_now())[:7]


class State:
    def __init__(self, path: Path | str = DEFAULT_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")  # a reader (status check) never blocks the run
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "State":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _write(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    # Cursors --------------------------------------------------------------------------------

    def cursor(self, source: str) -> str | None:
        row = self.db.execute("SELECT last_run_utc FROM cursors WHERE source = ?", (source,)).fetchone()
        return row["last_run_utc"] if row else None

    def set_cursor(self, source: str, last_run_utc: str) -> None:
        self._write("INSERT INTO cursors (source, last_run_utc) VALUES (?, ?) "
                    "ON CONFLICT(source) DO UPDATE SET last_run_utc = excluded.last_run_utc", (source, last_run_utc))

    # Bills ----------------------------------------------------------------------------------

    def bill(self, bill_key: str) -> dict | None:
        row = self.db.execute("SELECT * FROM bills WHERE bill_key = ?", (bill_key,)).fetchone()
        return dict(row) if row else None

    def unchanged(self, bill_key: str, change_token: str | None, content_hash: str | None = None) -> bool:
        """True when the stored token matches (and the hash too, when one is given)."""
        b = self.bill(bill_key)
        if b is None or b["change_token"] != change_token:
            return False
        return content_hash is None or b["content_hash"] == content_hash

    def record_bill(self, bill_key: str, source: str, change_token: str | None, content_hash: str | None,
                    seen: str | None = None) -> None:
        self._write("INSERT INTO bills (bill_key, source, change_token, content_hash, last_seen_utc) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(bill_key) DO UPDATE SET source = excluded.source, "
                    "change_token = excluded.change_token, content_hash = excluded.content_hash, "
                    "last_seen_utc = excluded.last_seen_utc",
                    (bill_key, source, change_token, content_hash, seen or utc_now()))

    def session_labels(self, state_code: str) -> set[str]:
        """The session labels of the bills seen for a state ("2025-2026"); special sessions left out."""
        rows = self.db.execute("SELECT bill_key FROM bills WHERE bill_key LIKE ?", (f"us-{state_code.lower()}/%",))
        return {k.split("/")[1] for (k,) in rows if "special" not in k.split("/")[1]}

    def note_needs_text(self, bill_key: str, reason: str, openstates_id: str = "") -> None:
        """A bill the API says changed in a way only new text can show (the API carries no text)."""
        self._write("INSERT INTO needs_text (bill_key, reason, openstates_id, seen_utc) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(bill_key) DO UPDATE SET reason = excluded.reason, seen_utc = excluded.seen_utc",
                    (bill_key, reason, openstates_id, utc_now()))

    def needs_text(self) -> dict[str, int]:
        return dict(self.db.execute("SELECT reason, COUNT(*) FROM needs_text GROUP BY reason").fetchall())

    # Queue ----------------------------------------------------------------------------------

    def enqueue(self, unit_id: str, bill_key: str, text_sha256: str) -> bool:
        """Queue a section. Returns True if it now needs classifying: new, or its text changed.
        The same text again is a no-op, whatever its status."""
        row = self.db.execute("SELECT text_sha256 FROM queue WHERE unit_id = ?", (unit_id,)).fetchone()
        if row and row["text_sha256"] == text_sha256:
            return False
        self._write("INSERT INTO queue (unit_id, bill_key, text_sha256, status, attempts) VALUES (?, ?, ?, 'pending', 0) "
                    "ON CONFLICT(unit_id) DO UPDATE SET bill_key = excluded.bill_key, "
                    "text_sha256 = excluded.text_sha256, status = 'pending', attempts = 0",
                    (unit_id, bill_key, text_sha256))
        return True

    def pending(self, limit: int | None = None, max_attempts: int = 3) -> list[dict]:
        sql = "SELECT * FROM queue WHERE status = 'pending' AND attempts < ? ORDER BY bill_key, unit_id"
        args: tuple = (max_attempts,)
        if limit is not None:
            sql += " LIMIT ?"
            args += (limit,)
        return [dict(r) for r in self.db.execute(sql, args)]

    def mark(self, unit_id: str, status: str) -> None:
        if status not in QUEUE_STATUSES:
            raise ValueError(f"status must be one of {QUEUE_STATUSES}")
        self._write("UPDATE queue SET status = ? WHERE unit_id = ?", (status, unit_id))

    def attempt(self, unit_id: str) -> int:
        """Count one classification attempt; returns the new count."""
        self._write("UPDATE queue SET attempts = attempts + 1 WHERE unit_id = ?", (unit_id,))
        return self.db.execute("SELECT attempts FROM queue WHERE unit_id = ?", (unit_id,)).fetchone()["attempts"]

    def queue_counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self.db.execute("SELECT status, COUNT(*) AS n FROM queue GROUP BY status")}

    # Runs -----------------------------------------------------------------------------------

    def start_run(self, started: str | None = None) -> int:
        return self._write("INSERT INTO runs (started) VALUES (?)", (started or utc_now(),)).lastrowid

    def finish_run(self, run_id: int, summary: dict, finished: str | None = None) -> None:
        self._write("UPDATE runs SET finished = ?, summary = ? WHERE id = ?",
                    (finished or utc_now(), json.dumps(summary, sort_keys=True), run_id))

    def run(self, run_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["summary"] = json.loads(out["summary"]) if out["summary"] else None
        return out

    # Source IDs -----------------------------------------------------------------------------

    def map_id(self, source: str, external_id, bill_key: str) -> None:
        self._write("INSERT INTO source_ids (source, external_id, bill_key) VALUES (?, ?, ?) "
                    "ON CONFLICT(source, external_id) DO UPDATE SET bill_key = excluded.bill_key",
                    (source, str(external_id), bill_key))

    def key_for(self, source: str, external_id) -> str | None:
        row = self.db.execute("SELECT bill_key FROM source_ids WHERE source = ? AND external_id = ?",
                              (source, str(external_id))).fetchone()
        return row["bill_key"] if row else None

    def id_for(self, source: str, bill_key: str) -> str | None:
        row = self.db.execute("SELECT external_id FROM source_ids WHERE source = ? AND bill_key = ?",
                              (source, bill_key)).fetchone()
        return row["external_id"] if row else None

    # API usage ------------------------------------------------------------------------------

    def count_queries(self, source: str, n: int = 1, month: str | None = None) -> int:
        """Add `n` queries for this month; returns the month's total."""
        m = month or month_of()
        self._write("INSERT INTO api_usage (source, month, queries) VALUES (?, ?, ?) "
                    "ON CONFLICT(source, month) DO UPDATE SET queries = queries + excluded.queries", (source, m, n))
        return self.queries(source, m)

    def queries(self, source: str, month: str | None = None) -> int:
        row = self.db.execute("SELECT queries FROM api_usage WHERE source = ? AND month = ?",
                              (source, month or month_of())).fetchone()
        return row["queries"] if row else 0
