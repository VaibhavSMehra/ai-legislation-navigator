"""Parse all downloaded BILLSTATUS XML into data/processed/billstatus/billstatus.jsonl.

One line per bill with sponsor, cosponsors, committees, latest action, related bills, and
the source file's hash and retrieval time. Parsing runs in parallel; output order follows
the manifest's package IDs, so reruns produce identical files.

Usage:
    python scripts/parse_billstatus.py [--workers N]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse import billstatus  # noqa: E402
from navigator.sources.bulk import RawStore  # noqa: E402

RAW = ROOT / "data" / "raw" / "billstatus"
OUT = ROOT / "data" / "processed" / "billstatus" / "billstatus.jsonl"


def parse_one(rec: dict) -> dict:
    d = billstatus.parse((RAW / rec["path"]).read_bytes())
    d.update(package_id=rec["package_id"], source="govinfo-bulkdata BILLSTATUS", source_url=rec["source_url"],
             retrieved_at=rec["retrieved_at"], content_hash="sha256:" + rec["sha256"])
    return d


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=default_workers(), help="processes (1 = serial)")
    args = parser.parse_args()

    records = sorted(RawStore(RAW).iter_records(), key=lambda r: r["package_id"])
    rows = pmap(parse_one, records, workers=args.workers)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Parsed {len(rows)} bills -> {OUT.relative_to(ROOT)}")
    print(f"  with sponsor: {sum(bool(r['sponsors']) for r in rows)}; "
          f"cosponsor links: {sum(len(r['cosponsors']) for r in rows)}; "
          f"committee referrals: {sum(len(r['committees']) for r in rows)}")
    print(f"  relationship types: {Counter(d['type'] for r in rows for x in r['related_bills'] for d in x['relationships']).most_common(6)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
