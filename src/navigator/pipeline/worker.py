"""The classification worker: drains the queue with the two-stage classifier and extraction.

Each pending section is classified (navigator.llm.runner.UnitClassifier, the same logic and
cache as scripts/classify_units.py) and, if it qualifies, its actors and concepts are extracted
(navigator.slice.llm_tasks.Tasks.extract). The result is written into the bill's processed
record and the queue row is marked done.

--max-llm-minutes: the worker checks the time before starting each section and stops cleanly
once the budget is spent; what is left stays pending and the next run picks it up. A section
that fails is retried on later runs and marked failed after MAX_ATTEMPTS.

`concurrency` sections are classified at once (config/llm.yaml ollama.concurrency; match it to the
Ollama server's OLLAMA_NUM_PARALLEL). The model calls run in threads; every write (record,
queue) happens here in the calling thread, one at a time, re-reading the record first, so two
sections of one bill finishing together can't overwrite each other.

Local model only (Ollama, config/llm.yaml): no external calls.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import yaml

from navigator.pipeline.process import apply_result, unit_context, unit_of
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


# With spread, bills of these tiers go first (then the rest): the bills an AI-law question is about.
FIRST_TIERS = ("core AI bill", "qualifying AI provision")
OMNIBUS_SECTIONS = 15  # a bill with this many pending sections (a budget bill) waits until the end


def priority_key(priority: list[str], rows: list[dict] | None = None, tiers: dict[str, str] | None = None):
    """Queue order: the priority states, then federal, then the other states (bill key order within).

    Given the pending rows (spread), bills are taken round-robin across jurisdictions instead: every
    jurisdiction's smallest pending bill, then its second smallest, ... (priority order within a round),
    so a run stopped early has still reached every state (config/pipeline.yaml legiscan.queue_spread)."""
    rank = {f"us-{c.lower()}": k for k, c in enumerate(priority)}
    nth: dict[str, int] = {}
    if rows is not None:
        # Within a jurisdiction, the bills with the fewest pending sections go first: an omnibus budget
        # bill with 200 AI-matching sections would otherwise hold the model for hours in round one.
        size: dict[str, int] = {}
        for r in rows:
            size[r["bill_key"]] = size.get(r["bill_key"], 0) + 1
        tiers = tiers or {}

        def group(b: str) -> int:  # 0: core and qualifying bills, 1: the rest, 2: omnibus bills
            return 2 if size[b] >= OMNIBUS_SECTIONS else (0 if tiers.get(b, FIRST_TIERS[0]) in FIRST_TIERS else 1)

        by_jur: dict[tuple[int, str], list[str]] = {}
        for b in sorted(size, key=lambda b: (size[b], b)):
            by_jur.setdefault((group(b), b.split("/", 1)[0]), []).append(b)
        # Rounds run within a group: every state's core bills before any state's passing mentions.
        nth = {b: group(b) * 1_000_000 + k for bills in by_jur.values() for k, b in enumerate(bills)}

    def key(row: dict):
        prefix = row["bill_key"].split("/", 1)[0]
        return (nth.get(row["bill_key"], 0), rank.get(prefix, len(rank) + (0 if prefix == "us-fed" else 1)),
                row["bill_key"], row["unit_id"])
    return key


def drain(state: State, store: RecordStore, classifier, tasks=None, matcher=None, max_minutes: float | None = None,
          clock=time.monotonic, priority: list[str] | None = None, concurrency: int = 1, spread: bool = False) -> dict:
    t0 = clock()
    calls0 = classifier.stats["calls"] + (getattr(tasks, "calls", 0) if tasks else 0)
    out = {"done": 0, "failed": 0, "stale": 0, "stopped_for_time": False, "failures": [], "bills": []}
    classifier.context = unit_context
    pending = state.pending(max_attempts=MAX_ATTEMPTS)
    tiers = {}
    if spread:
        for b in {r["bill_key"] for r in pending}:
            rec = store.load(b)
            tiers[b] = (rec or {}).get("tier", "")
    rows = iter(sorted(pending, key=priority_key(priority or [], pending if spread else None, tiers)))

    def work(rec: dict, sec: dict):
        s1, labels = classifier.classify(unit_of(rec, sec))
        extraction = tasks.extract(rec, sec, matcher) if (tasks is not None and s1["qualifies"]) else None
        return s1, labels, extraction

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        running: dict = {}

        def start_next() -> bool:
            for row in rows:
                if max_minutes is not None and (clock() - t0) / 60 >= max_minutes:
                    out["stopped_for_time"] = True
                    return False
                rec = store.load(row["bill_key"])
                sec = next((s for s in (rec or {}).get("sections", []) if s["unit_id"] == row["unit_id"]), None)
                if sec is None or sec["text_sha256"] != row["text_sha256"]:
                    state.mark(row["unit_id"], "done")  # superseded: the bill's newer text replaced this section
                    out["stale"] += 1
                    continue
                attempts = state.attempt(row["unit_id"])
                running[pool.submit(work, rec, sec)] = (row, attempts)
                return True
            return False

        for _ in range(max(1, concurrency)):
            if not start_next():
                break
        while running:
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for fut in done:
                row, attempts = running.pop(fut)
                try:
                    s1, labels, extraction = fut.result()
                except Exception as exc:  # noqa: BLE001 - one bad section must not stop the run
                    log.warning("%s: classification failed (attempt %d): %s", row["unit_id"], attempts, exc)
                    if attempts >= MAX_ATTEMPTS:
                        state.mark(row["unit_id"], "failed")
                        out["failed"] += 1
                    out["failures"].append({"unit_id": row["unit_id"], "attempt": attempts,
                                            "error": f"{type(exc).__name__}: {exc}"})
                else:
                    rec = store.load(row["bill_key"])  # fresh: another section of this bill may have been saved
                    sec = next((s for s in (rec or {}).get("sections", []) if s["unit_id"] == row["unit_id"]), None)
                    if sec is not None and sec["text_sha256"] == row["text_sha256"]:
                        apply_result(sec, s1, labels, extraction)
                        store.save(rec)
                        out["done"] += 1
                        if row["bill_key"] not in out["bills"]:
                            out["bills"].append(row["bill_key"])  # labeled this run: its graph needs an update
                    else:
                        out["stale"] += 1
                    state.mark(row["unit_id"], "done")
                if not out["stopped_for_time"]:
                    start_next()
    out["model_calls"] = classifier.stats["calls"] + (getattr(tasks, "calls", 0) if tasks else 0) - calls0
    out["minutes"] = round((clock() - t0) / 60, 2)
    out["pending_left"] = len(state.pending(max_attempts=MAX_ATTEMPTS))
    return out
