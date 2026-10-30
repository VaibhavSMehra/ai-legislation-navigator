"""Run the slice's local-model batch tasks over data/bills/ (Ollama; cached).

  extract    actors and regulated concepts for every classified provision -> data/processed/slice/extractions.json
  readings   two competing readings for every on-boundary provision -> data/processed/slice/readings.json
  summarize  a plain-language summary and tagline per bill -> data/processed/slice/bill_summaries.json

Usage:
    python scripts/slice_llm.py extract [--limit N]
    python scripts/slice_llm.py readings [--limit N]
    python scripts/slice_llm.py summarize [--limit N]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from navigator.slice import context, loader  # noqa: E402
from navigator.slice.llm_tasks import Tasks  # noqa: E402
from navigator.slice.matcher import Matcher  # noqa: E402

OUT = ROOT / "data" / "processed" / "slice"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task", choices=["extract", "readings", "summarize"])
    parser.add_argument("--limit", type=int, default=None, help="first N provisions (test runs)")
    args = parser.parse_args()

    tasks = Tasks()
    info = tasks.check()
    print(f"Ollama {info['server_version']}: {info['model']} ({info['quantization']})")
    bills = loader.load_bills(context.PATHS["bills"])
    if args.task == "summarize":
        return summarize(tasks, bills[: args.limit])
    matcher = Matcher.from_markdown(context.PATHS["vocabulary"])
    # extract: classified sections only (the rest get rule-based concepts at build time); cached, so
    # re-runs only call the model for sections it hasn't seen.
    jobs = [(b, s) for b in bills for s in b["sections"]
            if (s["classified"] if args.task == "extract" else s["on_boundary"])][: args.limit]
    t0, out = time.perf_counter(), []
    for k, (b, s) in enumerate(jobs, 1):
        out.append(tasks.extract(b, s, matcher) if args.task == "extract" else tasks.readings(b, s))
        if k % 20 == 0:
            print(f"  {k}/{len(jobs)} ({time.perf_counter() - t0:.0f}s)", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / ("extractions.json" if args.task == "extract" else "readings.json")
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.task == "extract":
        print(f"{len(out)} provisions: {sum(len(r['actors']) for r in out)} actors, "
              f"{sum(len(r['concepts']) for r in out)} concepts kept, {sum(r['dropped'] for r in out)} dropped "
              f"(quote not verbatim) in {time.perf_counter() - t0:.0f}s -> {path.relative_to(ROOT)}")
    else:
        anchored = sum(1 for r in out for x in r["readings"] if x["start"] is not None)
        print(f"{len(out)} provisions, {sum(len(r['readings']) for r in out)} readings ({anchored} with a verbatim "
              f"anchor) in {time.perf_counter() - t0:.0f}s -> {path.relative_to(ROOT)}")
    return 0


def summarize(tasks, bills) -> int:
    t0, out = time.perf_counter(), []
    for k, b in enumerate(bills, 1):
        out.append(tasks.summarize_bill(b))
        if k % 10 == 0:
            print(f"  {k}/{len(bills)} ({time.perf_counter() - t0:.0f}s)", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "bill_summaries.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    kept = sum(len(r["sentences"]) for r in out)
    print(f"{len(out)} bills: {sum(1 for r in out if r['sentences'])} summarized, {kept} sentences kept, "
          f"{sum(r['dropped'] for r in out)} dropped (no valid section), {sum(1 for r in out if r['tagline'])} taglines "
          f"in {time.perf_counter() - t0:.0f}s -> {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
