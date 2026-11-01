"""Enrichment for the bills a run touched, after classification and before the graph upsert.

  summary    the AI-drafted plain-language summary and tagline (local model; slice.llm_tasks
             summarize_bill), once every AI section of the bill is classified. Cached by the
             sections' text hashes, so an unchanged bill costs nothing. Stored on the record
             (rec["summary"]), which the graph builder reads.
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
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
TORF_RESULTS = ROOT / "data" / "torf" / "results.json"


def summarize(tasks, rec: dict) -> bool:
    """Add rec["summary"] when every AI section is classified. Returns True if one was written."""
    secs = rec.get("sections") or []
    if not secs or not all(s.get("classified") for s in secs):
        return False  # a later run, after the worker finishes the bill, summarizes it
    out = tasks.summarize_bill(rec)
    rec["summary"] = out if out.get("sentences") else None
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

    def update(self, rec: dict) -> int:
        """Score the record's sections not yet scored for their current text. Returns how many."""
        if not self.enabled:
            return 0
        from navigator.torf import interpret
        res = self._load()
        todo = [s for s in rec.get("sections", [])
                if res["provisions"].get(s["id"], {}).get("text_sha256") != s["text_sha256"]]
        if not todo:
            return 0
        if self.parser is None:
            from navigator.torf.parser import StanzaParser
            self.parser = StanzaParser()
        for s, sentences in zip(todo, self.parser.parse_many([s["text"] for s in todo])):
            r = interpret.analyze(s["text"], sentences, self.C)  # S_0 = 0: state preambles aren't loaded
            r["text_sha256"], r["preamble_s0"] = s["text_sha256"], False
            res["provisions"][s["id"]] = r
            self.updated += 1
        return len(todo)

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
