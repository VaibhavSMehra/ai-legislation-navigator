"""Find AI candidate bills in the 119th Congress with the GovInfo search API.

Runs one search per term in config/terms.yaml (BILLS collection, 119th Congress),
merges the results, removes duplicates by package ID, and writes
data/processed/candidates.json.

Re-running merges into the existing file: packages are never duplicated, and each
package keeps the time it was first retrieved.

Usage:
    python scripts/fetch_candidates.py              # test run, 25 results per term
    python scripts/fetch_candidates.py --limit 0    # no limit (full pull)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))  # run from a checkout without installing the package

from navigator.sources.govinfo import GovInfoClient, load_api_key  # noqa: E402

SCOPE = "collection:BILLS congress:119"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_terms(path: Path) -> list[dict]:
    """Load the [{term, query}] entries from a terms YAML file."""
    with path.open(encoding="utf-8") as f:
        entries = yaml.safe_load(f)["terms"]
    for e in entries:
        if not e.get("term") or not e.get("query"):
            raise ValueError(f"{path}: every entry needs 'term' and 'query': {e!r}")
    return entries


def load_existing(path: Path) -> dict[str, dict]:
    """Return existing candidates keyed by package ID, or {} if there's no file yet."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return {p["package_id"]: p for p in json.load(f)["packages"]}


def write_atomic(path: Path, data: dict) -> None:
    """Write JSON through a temp file and rename, so an interrupted run can't leave a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=25, help="max results per term (0 = no limit; default 25)")
    parser.add_argument("--terms", type=Path, default=ROOT / "config" / "terms.yaml")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "candidates.json")
    args = parser.parse_args()
    limit = args.limit or None

    terms = load_terms(args.terms)
    client = GovInfoClient(load_api_key())
    packages = load_existing(args.out)
    before = len(packages)
    term_stats = []

    for entry in terms:
        term, query = entry["term"], entry["query"]
        full_query = f"{SCOPE} ({query})"
        hits = 0
        for result in client.search(full_query, limit=limit):
            hits += 1
            pid = result["packageId"]
            rec = packages.get(pid)
            if rec is None:
                rec = packages[pid] = {
                    "package_id": pid,
                    "title": result.get("title"),
                    "matched_terms": [],
                    "retrieved_at": utc_now(),
                    "source": "govinfo",
                    "source_url": result.get("resultLink"),
                }
            if term not in rec["matched_terms"]:
                rec["matched_terms"] = sorted([*rec["matched_terms"], term])
        term_stats.append({"term": term, "query": full_query, "hits": hits, "total_available": client.last_count})
        print(f"  {term:<26} {hits:>5} fetched / {client.last_count or 0:>5} available", flush=True)

    write_atomic(
        args.out,
        {
            "generated_at": utc_now(),
            "source": "GovInfo search API (https://api.govinfo.gov/search)",
            "limit_per_term": limit,
            "terms": term_stats,
            "packages": sorted(packages.values(), key=lambda p: p["package_id"]),
        },
    )

    print()
    print(f"{'term':<26} {'hits':>6}")
    print("-" * 33)
    for s in term_stats:
        print(f"{s['term']:<26} {s['hits']:>6}")
    print("-" * 33)
    print(f"Unique packages: {len(packages)} ({len(packages) - before} new this run)")
    print(f"Saved to {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
