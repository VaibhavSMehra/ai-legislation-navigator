"""The classification worker: drains the queue with the two-stage classifier and extraction.

Each pending section is classified (navigator.llm.runner.UnitClassifier, the same logic and
cache as scripts/classify_units.py) and, if it qualifies, its actors and concepts are extracted
(navigator.slice.llm_tasks.Tasks.extract). The result is written into the bill's processed
record and the queue row is marked done.

--max-llm-minutes: the worker checks the time before starting each section and stops cleanly
once the budget is spent; what is left stays pending and the next run picks it up. A section
that fails is retried on later runs and marked failed after MAX_ATTEMPTS.

Local model only (Ollama, config/llm.yaml): no external calls.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import yaml

from navigator.pipeline.process import apply_result, context_of, unit_of
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
MAX_ATTEMPTS = 3


def make_classifier(cache_only: bool = False):
    """The real classifier: config/llm.yaml, the local taxonomy (confidential, gitignored), Ollama.
    With cache_only it never reaches the model (used while screening)."""
    from navigator.llm.cache import DiskCache
    from navigator.llm.ollama_client import OllamaClient
    from navigator.llm.runner import UnitClassifier
    from navigator.tagging.legal_effect import Lexicon

    llm = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    client = OllamaClient(llm["ollama"], llm["refuse_model_substrings"])
    return UnitClassifier(llm, tax, client, DiskCache(ROOT / "data" / "cache" / "llm"), cache_only=cache_only,
                          lexicon=Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml"))


def priority_key(priority: list[str]):
    """Queue order: the priority states, then federal, then the other states (bill key order within)."""
    rank = {f"us-{c.lower()}": k for k, c in enumerate(priority)}

    def key(row: dict):
        prefix = row["bill_key"].split("/", 1)[0]
        return (rank.get(prefix, len(rank) + (0 if prefix == "us-fed" else 1)), row["bill_key"], row["unit_id"])
    return key


def drain(state: State, store: RecordStore, classifier, tasks=None, matcher=None, max_minutes: float | None = None,
          clock=time.monotonic, priority: list[str] | None = None) -> dict:
    t0 = clock()
    calls0 = classifier.stats["calls"] + (getattr(tasks, "calls", 0) if tasks else 0)
    out = {"done": 0, "failed": 0, "stale": 0, "stopped_for_time": False, "failures": [], "bills": []}
    for row in sorted(state.pending(max_attempts=MAX_ATTEMPTS), key=priority_key(priority or [])):
        if max_minutes is not None and (clock() - t0) / 60 >= max_minutes:
            out["stopped_for_time"] = True
            break
        rec = store.load(row["bill_key"])
        sec = next((s for s in (rec or {}).get("sections", []) if s["unit_id"] == row["unit_id"]), None)
        if sec is None or sec["text_sha256"] != row["text_sha256"]:
            state.mark(row["unit_id"], "done")  # superseded: the bill's newer text replaced this section
            out["stale"] += 1
            continue
        attempts = state.attempt(row["unit_id"])
        try:
            classifier.context = context_of(rec)
            s1, labels = classifier.classify(unit_of(rec, sec))
            extraction = tasks.extract(rec, sec, matcher) if (tasks is not None and s1["qualifies"]) else None
        except Exception as exc:  # noqa: BLE001 - one bad section must not stop the run
            log.warning("%s: classification failed (attempt %d): %s", row["unit_id"], attempts, exc)
            if attempts >= MAX_ATTEMPTS:
                state.mark(row["unit_id"], "failed")
                out["failed"] += 1
            out["failures"].append({"unit_id": row["unit_id"], "attempt": attempts, "error": f"{type(exc).__name__}: {exc}"})
            continue
        apply_result(sec, s1, labels, extraction)
        store.save(rec)
        state.mark(row["unit_id"], "done")
        out["done"] += 1
        if row["bill_key"] not in out["bills"]:
            out["bills"].append(row["bill_key"])  # labeled this run: its graph needs an update
    out["model_calls"] = classifier.stats["calls"] + (getattr(tasks, "calls", 0) if tasks else 0) - calls0
    out["minutes"] = round((clock() - t0) / 60, 2)
    out["pending_left"] = len(state.pending(max_attempts=MAX_ATTEMPTS))
    return out
