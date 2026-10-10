"""Report how many known AI bills appear in the GovInfo candidate list.

Matches tests/fixtures/known_ai_bills.json against data/processed/candidates.json
at the bill level, keyed on (congress, bill_type, number): a bill counts as found
if any of its text versions is a candidate.

Usage:
    python scripts/check_recall.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from export_candidates import parse_package_id  # noqa: E402


def main() -> int:
    known = json.loads((ROOT / "tests" / "fixtures" / "known_ai_bills.json").read_text(encoding="utf-8"))["bills"]
    candidates = json.loads((ROOT / "data" / "processed" / "candidates.json").read_text(encoding="utf-8"))

    found_terms: dict[tuple, set[str]] = {}
    for p in candidates["packages"]:
        congress, btype, number, _ = parse_package_id(p["package_id"])
        found_terms.setdefault((congress, btype, number), set()).update(p["matched_terms"])

    hits = 0
    for b in known:
        terms = found_terms.get((b["congress"], b["bill_type"], b["number"]))
        hits += terms is not None
        status = f"FOUND  ({', '.join(sorted(terms))})" if terms else "MISSED"
        print(f"{status:<50} {b['bill_type'].upper()} {b['number']:<6} {b['title'][:70]}")
    print(f"\nRecall: {hits}/{len(known)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
