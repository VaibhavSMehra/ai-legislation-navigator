"""Demo readiness: ask a running Navigator ~190 questions an audience might, check every answer,
and write a report (data/eval/readiness/<time>.html and .json, plus latest.html).

    python scripts/demo_readiness.py [--url http://127.0.0.1:8001] [--only coverage,edge] [--no-screens]

Start the app first (CHAT_MODE=conversational for the local model). Exit code 1 if anything failed.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import readiness, readiness_report  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default=os.environ.get("NAVIGATOR_URL", "http://127.0.0.1:8001"))
    ap.add_argument("--only", help="comma-separated categories or prompt ids")
    ap.add_argument("--no-screens", action="store_true", help="skip the screens and API sweep")
    ap.add_argument("--out", default=str(ROOT / "data" / "eval" / "readiness"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{time.strftime('%Y%m%d-%H%M')}.html"
    report = readiness.run(a.url, os.environ.get("APP_PASSWORD") or None,
                           set(a.only.split(",")) if a.only else None, screens=not a.no_screens,
                           progress=lambda m: print(m, flush=True), journal=path.with_suffix(".jsonl"))
    readiness_report.write(report, path)
    shutil.copy(path, out / "latest.html")
    shutil.copy(path.with_suffix(".json"), out / "latest.json")
    s = readiness.summary(report)
    print(f"\n{s['pass']} passed, {s['warn']} warnings, {s['fail']} failed of {s['total']}; "
          f"{s['checks_passed']}/{s['checks']} checks; median {s['median_s']} s, p95 {s['p95_s']} s\nreport: {path}")
    return 1 if s["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
