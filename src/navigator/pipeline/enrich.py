"""Enrichment for the bills a run touched, after classification and before the graph upsert.

  summary    the AI-drafted plain-language summary and tagline (local model; slice.llm_tasks
             summarize_bill), once every AI section of the bill is classified. Cached by the
             sections' text hashes, so an unchanged bill costs nothing. Stored on the record
             (rec["summary"]), which the graph builder reads. A summary whose wording happens to
             repeat a taxonomy title or definition is dropped (the public graph must carry no
             taxonomy text, and the export refuses one that does); the bill goes unsummarized.
  TORF       tonal scores and competing readings for the bill's sections (navigator.torf), merged
             into data/torf/results.json (local, gitignored). Skipped when the constants file
             (config/torf_constants.yaml) is absent, as on a hosted machine.

Companion links come from the sources (Congress.gov "Identical bill", LegiScan "Same As") and
official links are built by the graph builder; neither needs a step here.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
TORF_RESULTS = ROOT / "data" / "torf" / "results.json"
TAXONOMY = ROOT / "ontology" / "aaa_codes.ttl"  # local only (gitignored); absent on a hosted machine
_taxonomy = None


def _local_taxonomy():
    global _taxonomy
    if _taxonomy is None:
        from rdflib import Graph
        _taxonomy = Graph().parse(TAXONOMY) if TAXONOMY.exists() else Graph()
    return _taxonomy


def summarize(tasks, rec: dict, taxonomy=None) -> bool:
    """Add rec["summary"] when every AI section is classified. Returns True if one was written.
    `taxonomy` (an rdflib Graph) defaults to the local AAA codes file."""
    secs = rec.get("sections") or []
    if not secs or not all(s.get("classified") for s in secs):
        return False  # a later run, after the worker finishes the bill, summarizes it
    out = tasks.summarize_bill(rec)
    rec["summary"] = out if out.get("sentences") else None
    if rec["summary"] is not None:
        from navigator.slice import public
        blob = "\n".join([out.get("tagline", "")] + [s.get("text", "") for s in out["sentences"]])
        if public.text_leaks(blob, taxonomy if taxonomy is not None else _local_taxonomy()):
            # Logged by bill only: the matching text is confidential.
            log.warning("%s: summary dropped, its wording repeats taxonomy text", rec.get("id"))
            rec["summary"] = None
    return rec["summary"] is not None


class TorfUpdater:
    """Scores sections with TORF and merges them into the local results file (one write per run)."""

    def __init__(self, results_path: Path = TORF_RESULTS, parser=None) -> None:
        from navigator.torf import constants
        self.C = constants.load()
        self.path = results_path
        self.parser = parser
        self.results = None
        self.updated = 0

    @property
    def enabled(self) -> bool:
        return self.C is not None

    def _load(self) -> dict:
        if self.results is None:
            self.results = (json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists()
                            else {"run": {}, "provisions": {}})
        return self.results

    def _todo(self, rec: dict) -> list[dict]:
        res = self._load()
        return [s for s in rec.get("sections", [])
                if res["provisions"].get(s["id"], {}).get("text_sha256") != s["text_sha256"]
                and not (s["id"] in res["provisions"] and "text_sha256" not in res["provisions"][s["id"]])]

    def update(self, rec: dict, deadline: float | None = None, chunk: int = 20) -> int:
        """Score the record's sections not yet scored for their current text, a chunk at a time,
        stopping at `deadline` (time.monotonic()); what's left is scored by a later run. Sections
        scored by scripts/build_torf.py (no text hash) are kept. Returns how many were scored."""
        if not self.enabled:
            return 0
        from navigator.torf import interpret
        res = self._load()
        todo = self._todo(rec)
        done = 0
        for i in range(0, len(todo), chunk):
            if deadline is not None and time.monotonic() >= deadline:
                break
            if self.parser is None:
                from navigator.torf.parser import StanzaParser
                self.parser = StanzaParser()
            part = todo[i:i + chunk]
            for s, sentences in zip(part, self.parser.parse_many([s["text"] for s in part])):
                r = interpret.analyze(s["text"], sentences, self.C)  # S_0 = 0: state preambles aren't loaded
                r["text_sha256"], r["preamble_s0"] = s["text_sha256"], False
                res["provisions"][s["id"]] = r
                self.updated += 1
                done += 1
        return done

    def backlog(self, store, deadline: float | None = None) -> int:
        """Score sections of any stored bill that no run has scored yet, until `deadline`."""
        if not self.enabled:
            return 0
        n = 0
        for rec in store.all():
            if deadline is not None and time.monotonic() >= deadline:
                break
            n += self.update(rec, deadline)
        return n

    def remaining(self, store) -> int:
        """Sections still waiting for TORF scores."""
        return sum(len(self._todo(rec)) for rec in store.all()) if self.enabled else 0

    def save(self) -> None:
        if not self.enabled or not self.updated:
            return
        from datetime import datetime, timezone
        res = self._load()
        res["run"] = {**res.get("run", {}), "provisions": len(res["provisions"]),
                      "updated_by_pipeline": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "parser": getattr(self.parser, "identity", res.get("run", {}).get("parser", "")),
                      "constants_version": self.C.version, "constants_hash": self.C.digest, "preliminary": self.C.preliminary}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
