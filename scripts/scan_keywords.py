"""Scan downloaded bill XML for AI terms and write data/processed/candidates.json.

Reads every file in data/raw/bills/manifest.jsonl, extracts its full text, and
matches the patterns in config/terms.yaml. The output keeps the format used by
fetch_candidates.py, adding a content hash and per-term match counts.

The file is rebuilt from scratch on each run. If the existing candidates.json
came from GovInfo search, it is first kept as candidates_search.json for comparison.

Usage:
    python scripts/scan_keywords.py
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fetch_candidates import load_terms, utc_now, write_atomic  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.keywords import compile_terms, match_counts  # noqa: E402
from navigator.sources.bulk import RawStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", type=Path, default=ROOT / "data" / "raw" / "bills")
    parser.add_argument("--terms", type=Path, default=ROOT / "config" / "terms.yaml")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "candidates.json")
    parser.add_argument("--limit", type=int, default=None, help="scan only the first N files")
    args = parser.parse_args()

    entries = load_terms(args.terms)
    terms = compile_terms(entries)
    store = RawStore(args.raw)
    records = sorted(store.iter_records(), key=lambda r: r["package_id"])[: args.limit]

    packages, hits = [], Counter()
    for i, rec in enumerate(records, 1):
        root = bill_text.parse((args.raw / rec["path"]).read_bytes())
        counts = match_counts(bill_text.full_text(root), terms)
        if counts:
            hits.update(counts.keys())
            packages.append({
                "package_id": rec["package_id"],
                "title": bill_text.title(root),
                "matched_terms": sorted(counts),
                "match_counts": counts,
                "retrieved_at": rec["retrieved_at"],
                "source": rec["source"],
                "source_url": rec["source_url"],
                "content_hash": "sha256:" + rec["sha256"],
            })
        if i % 2000 == 0:
            print(f"  scanned {i}/{len(records)}", flush=True)

    # Keep the old search-based output around once, for comparison.
    if args.out.exists():
        old = json.loads(args.out.read_text(encoding="utf-8"))
        if old.get("source", "").startswith("GovInfo search"):
            args.out.replace(args.out.with_name("candidates_search.json"))

    write_atomic(
        args.out,
        {
            "generated_at": utc_now(),
            "source": "GovInfo bulk data (https://www.govinfo.gov/bulkdata/BILLS), scanned locally",
            "limit_per_term": None,
            "files_scanned": len(records),
            "terms": [
                {"term": e["term"], "patterns": e["patterns"], "case_sensitive": bool(e.get("case_sensitive")),
                 "hits": hits[e["term"]]}
                for e in entries
            ],
            "packages": packages,
        },
    )

    print(f"\n{'term':<26} {'versions':>9}")
    print("-" * 36)
    for e in entries:
        print(f"{e['term']:<26} {hits[e['term']]:>9}")
    print("-" * 36)
    print(f"Scanned {len(records)} files; {len(packages)} matched at least one term.")
    print(f"Saved to {args.out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
