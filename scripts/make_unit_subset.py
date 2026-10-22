"""Write the units of a given list of bills to a JSONL file for classification.

Bills come from an Excel sheet (a "Bill" column, e.g. "H.R. 1234") or a CSV with a "bill"
column. Per-bill caps keep a seeded-hash subset of a large bill's units (same method as
build_samples.py, so removing one unit doesn't reshuffle the rest).

Usage:
    python scripts/make_unit_subset.py --xlsx relevant_bills_index_with_sample45.xlsx \\
        --sheet "Taxonomy sample 45" --cap "S. 2296=10" --out data/processed/units/sample45_v2_units.jsonl
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
UNITS = ROOT / "data" / "processed" / "units" / "units.jsonl"


def bills_from_xlsx(path: Path, sheet: str) -> list[str]:
    rows = list(load_workbook(path, read_only=True, data_only=True)[sheet].iter_rows(values_only=True))
    header_row = next(i for i, r in enumerate(rows) if r and "Bill" in r)
    col = rows[header_row].index("Bill")
    return [r[col] for r in rows[header_row + 1:] if r and r[col]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--xlsx", type=Path)
    parser.add_argument("--sheet")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--cap", action="append", default=[], help='"BILL=N", repeatable')
    parser.add_argument("--seed", type=int, default=119)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    bills = (bills_from_xlsx(args.xlsx, args.sheet) if args.xlsx
             else [r["bill"] for r in csv.DictReader(args.csv.open(encoding="utf-8"))])
    caps = {c.rsplit("=", 1)[0].strip(): int(c.rsplit("=", 1)[1]) for c in args.cap}
    by_bill = defaultdict(list)
    for line in UNITS.open(encoding="utf-8"):
        u = json.loads(line)
        if u["bill"] in set(bills):
            by_bill[u["bill"]].append(u)
    missing = [b for b in bills if not by_bill[b]]
    out = []
    for b in bills:
        units = by_bill[b]
        if b in caps and len(units) > caps[b]:
            units = sorted(units, key=lambda u: hashlib.sha1(f"{args.seed}|{u['unit_id']}".encode()).hexdigest())[: caps[b]]
        out += sorted(units, key=lambda u: u["section_index"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        for u in out:
            f.write(json.dumps(u, ensure_ascii=False) + "\n")
    src = args.xlsx or args.csv
    meta = {"source": str(src.name), "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
            "sheet": args.sheet, "bills": len(bills), "units": len(out), "caps": caps, "seed": args.seed,
            "bills_without_units": missing}
    args.out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"{len(bills)} bills, {len(out)} units -> {args.out}; caps {caps}; missing {missing}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
