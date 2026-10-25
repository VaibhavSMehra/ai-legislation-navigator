"""Run the slice's local-model batch tasks over data/bills/ (Ollama; cached).

  extract    actors and regulated concepts for every provision -> data/processed/slice/extractions.json
  readings   two competing readings for every on-boundary provision -> data/processed/slice/readings.json

Usage:
    python scripts/slice_llm.py extract [--limit N]
    python scripts/slice_llm.py readings [--limit N]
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
    parser.add_argument("task", choices=["extract", "readings"])
    parser.add_argument("--limit", type=int, default=None, help="first N provisions (test runs)")
    args = parser.parse_args()

    tasks = Tasks()
    info = tasks.check()
    print(f"Ollama {info['server_version']}: {info['model']} ({info['quantization']})")
    bills = loader.load_bills(context.PATHS["bills"])
    matcher = Matcher.from_markdown(context.PATHS["vocabulary"])
    jobs = [(b, s) for b in bills for s in b["sections"] if args.task == "extract" or s["on_boundary"]][: args.limit]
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


if __name__ == "__main__":
    raise SystemExit(main())
