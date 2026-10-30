"""Record live responses for the pipeline's source tests (tests/fixtures/pipeline/).

Runs a source's changes() over a short window and fetch() for the first N bills that have text,
through a recording HTTP session, then trims the listings to those bills so the fixture is
small and self-contained. API keys are stripped from every URL, and the save refuses to write if
a key value appears anywhere in the recorded text.

Usage:
    python scripts/record_pipeline_fixtures.py federal --since 2026-10-30T00:00:00Z --now 2026-10-30T06:00:00Z --limit 3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from navigator.pipeline.replay import RecordingSession  # noqa: E402
from navigator.sources.http import HttpClient  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "pipeline"


def record_federal(args) -> int:
    from navigator.pipeline.sources.federal import FederalSource
    from navigator.sources import congress, govinfo

    session = RecordingSession()
    http = HttpClient(delay=1.0, max_retries=2, session=session)
    gk, ck = govinfo.load_api_key(), congress.load_api_key()
    src = FederalSource(govinfo.GovInfoClient(gk, http), congress.CongressClient(ck, http), now=lambda: args.now)
    changes = src.changes(args.since)
    kept = []
    for ch in changes:
        if len(kept) >= args.limit:
            break
        before = set(session.recorded)
        try:
            src.fetch(ch["bill_key"])
            kept.append(ch["bill_key"])
        except Exception as exc:  # noqa: BLE001 - e.g. no text yet: drop its responses, try the next
            print(f"  skip {ch['bill_key']}: {type(exc).__name__}")
            for k in set(session.recorded) - before:
                del session.recorded[k]
    # Trim both listings to the kept bills, so replaying them asks for nothing unrecorded.
    keep_pkgs = {k.split("/", 1)[1].replace("/", "") for k in kept}  # "119hr58"
    for key, r in session.recorded.items():
        if "/collections/BILLS/" in key:
            body = json.loads(r["body"])
            body["packages"] = [p for p in body["packages"]
                                if any(p["packageId"].startswith(f"BILLS-{x}") and p["packageId"][len(f"BILLS-{x}")].isalpha()
                                       for x in keep_pkgs)]
            body["count"], body["nextPage"] = len(body["packages"]), None
            r["body"] = json.dumps(body)
        elif "/v3/bill/119?" in key:
            body = json.loads(r["body"])
            body["bills"] = [b for b in body["bills"] if f"{b['congress']}{b['type'].lower()}{b['number']}" in keep_pkgs]
            body["pagination"] = {"count": len(body["bills"])}
            r["body"] = json.dumps(body)
    # Pages after the first of a listing are no longer reachable once trimmed.
    session.recorded = {k: v for k, v in session.recorded.items() if "offsetMark=A" not in k and "offset=" not in k}
    path = OUT / "federal.json"
    session.save(path, secrets=[gk, ck])
    (OUT / "federal.meta.json").write_text(json.dumps({"since": args.since, "now": args.now, "bills": kept}, indent=1) + "\n",
                                           encoding="utf-8")
    print(f"{len(changes)} changes listed; kept {len(kept)} bills: {kept}")
    print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size // 1024} KB, {len(session.recorded)} responses)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", choices=["federal"])
    ap.add_argument("--since", required=True)
    ap.add_argument("--now", required=True, help="end of the window (fixed, so the replay URLs match)")
    ap.add_argument("--limit", type=int, default=3)
    args = ap.parse_args()
    return record_federal(args)


if __name__ == "__main__":
    raise SystemExit(main())
