"""Classify units against the client taxonomy with a local model (Ollama). PRELIMINARY.

Two stages per unit (src/navigator/llm/classify.py). Every call is cached on disk, keyed by
section text hash, stage, cluster, prompt version, taxonomy version, provider, and model.
A label is accepted when its code belongs to the cluster called, its evidence quote is a
verbatim substring of the section, and the JSON is valid; everything else goes to review.

Outputs in data/processed/taxonomy/ (or --out):
  stage1.jsonl        qualifies / clusters / reason per unit
  labels.jsonl        every stage-2 label with status (accepted / review) and problems
  accepted_labels.jsonl  accepted labels, read by scripts/build_graph.py as hasTopic edges
  run_stats.json      calls, seconds per call, tokens, peak GPU memory, context warnings

Usage:
    python scripts/classify_units.py                          # the 45-bill sample units
    python scripts/classify_units.py --limit 20 --concurrency 2 --no-cache-read --out <dir>
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fetch_candidates import utc_now  # noqa: E402
from navigator.llm import classify as C  # noqa: E402
from navigator.llm.cache import DiskCache  # noqa: E402
from navigator.llm.ollama_client import OllamaClient  # noqa: E402
from navigator.llm.runner import UnitClassifier  # noqa: E402
from navigator.tagging.legal_effect import Lexicon  # noqa: E402

UNITS = ROOT / "data" / "processed" / "units"


class GpuMonitor:
    """Samples nvidia-smi memory.used once a second; reports the peak (MiB)."""

    def __init__(self) -> None:
        self.peak, self._stop = 0, threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=5).stdout
                self.peak = max(self.peak, int(out.split()[0]))
            except Exception:
                pass
            self._stop.wait(1.0)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=5)


def load_definitions() -> dict[tuple[str, str], str]:
    """(bill, term lower) -> definition excerpt, from the graph's DefinedTerm nodes."""
    out = {}
    path = ROOT / "data" / "processed" / "graph" / "nodes.csv"
    if path.exists():
        for r in csv.DictReader(path.open(encoding="utf-8")):
            if r["type"] == "DefinedTerm":
                p = json.loads(r["properties"])
                out[(p["bill"], p["name"].lower())] = p["definition_excerpt"]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--units", type=Path, default=UNITS / "sample_units.jsonl")
    parser.add_argument("--limit", type=int, default=None, help="first N units (test runs)")
    parser.add_argument("--concurrency", type=int, default=None, help="parallel requests (default: config)")
    parser.add_argument("--no-cache-read", action="store_true", help="call the model even if cached (timing tests)")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "taxonomy")
    args = parser.parse_args()

    llm = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
    ocfg, ucfg = llm["ollama"], llm["units"]
    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    client = OllamaClient(ocfg, llm["refuse_model_substrings"])
    info = client.check()
    concurrency = args.concurrency or ocfg["concurrency"]
    print(f"Ollama {info['server_version']}: {info['model']} ({info['parameters']}, {info['quantization']}), "
          f"num_ctx {ocfg['num_ctx']}, concurrency {concurrency}")

    cache = DiskCache(ROOT / "data" / "cache" / "llm")
    definitions = load_definitions()
    lexicon = Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml")
    units = [json.loads(l) for l in args.units.open(encoding="utf-8")][: args.limit]
    titles = {r["bill"]: r["title"] for r in csv.DictReader((UNITS / "bill_set.csv").open(encoding="utf-8"))}

    def context(u: dict) -> dict:
        """Bill title and definition excerpts (AI-defined terms first, up to max_definition_chars)."""
        defs = sorted(u["defined_terms_used"], key=lambda d: not d["ai_defined"])
        lines, used = [], 0
        for d in defs:
            ex = definitions.get((u["bill"], d["term"].lower()))
            if ex and used < ucfg["max_definition_chars"]:
                line = f"- {d['term']}: {ex}"[: ucfg["max_definition_chars"] - used]
                lines.append(line)
                used += len(line)
        return {"bill_title": titles.get(u["bill"], ""), "definitions": "\n".join(lines)}

    # The two stages, cross-cutting check, cap and retry live in navigator.llm.runner (shared with
    # the pipeline worker); cache keys are unchanged.
    clf = UnitClassifier(llm, tax, client, cache, context=context, cache_read=not args.no_cache_read, lexicon=lexicon)
    stats = clf.stats
    t0 = time.perf_counter()
    with GpuMonitor() as gpu:
        s1, labels, jobs = clf.classify_all(units, concurrency)
    retries = [None] * clf.last_retries
    wall = time.perf_counter() - t0
    loaded = client.loaded()

    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("stage1.jsonl", s1), ("labels.jsonl", labels),
                       ("accepted_labels.jsonl", [l for l in labels if l["status"] == "accepted"])):
        with (args.out / name).open("w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    secs = sorted(stats["seconds"])
    run = {
        "generated_at": utc_now(), "model": info, "num_ctx": ocfg["num_ctx"], "concurrency": concurrency,
        "units": len(units), "qualifying_units": sum(r["qualifies"] for r in s1),
        "stage2_calls_needed": len(jobs), "stage1_retries": len(retries),
        "cross_cutting_calls": sum(1 for j in jobs if j[2] == "cross_cutting"),
        "model_calls": stats["calls"], "cache_hits": stats["cached"],
        "wall_seconds": round(wall, 1),
        "seconds_per_call_mean": round(sum(secs) / len(secs), 2) if secs else None,
        "seconds_per_call_median": round(secs[len(secs) // 2], 2) if secs else None,
        "throughput_calls_per_min": round(60 * stats["calls"] / wall, 1) if wall and stats["calls"] else None,
        "prompt_tokens": stats["prompt_tokens"], "output_tokens": stats["output_tokens"],
        "peak_gpu_mib": gpu.peak, "ollama_loaded": [{"name": m["name"], "size_vram": m.get("size_vram"),
                                                       "context_length": m.get("context_length")} for m in loaded],
        "ctx_warnings": len(stats["warnings"]), "invalid_json_retries": stats["invalid_json_retries"],
        "labels": len(labels), "accepted": sum(l["status"] == "accepted" for l in labels),
    }
    (args.out / "run_stats.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: run[k] for k in ("units", "qualifying_units", "model_calls", "cache_hits", "wall_seconds",
                                           "seconds_per_call_mean", "throughput_calls_per_min", "peak_gpu_mib",
                                           "ctx_warnings", "labels", "accepted")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
