"""Export data/processed/candidates.json as a shareable Markdown list.

Groups packages (bill versions) by bill and links each bill to its public pages
on Congress.gov and GovInfo. The API `source_url` needs a key, so it isn't used here.

Usage:
    python scripts/export_candidates.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "src"))
# Moved to src/navigator/sources/packages.py (the pipeline needs them); re-exported for the scripts.
from navigator.sources.packages import BILL_TYPES, PACKAGE_RE, parse_package_id  # noqa: E402,F401


VERSION_ORDER = ["ih", "is", "rh", "rs", "eh", "es", "enr"]


def version_rank(pid: str) -> int:
    """Sort key putting the earliest legislative stage first; unknown codes go last."""
    version = parse_package_id(pid)[3]
    return VERSION_ORDER.index(version) if version in VERSION_ORDER else len(VERSION_ORDER)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="src", type=Path, default=ROOT / "data" / "processed" / "candidates.json")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "candidates.md")
    args = parser.parse_args()

    data = json.loads(args.src.read_text(encoding="utf-8"))

    # Group versions by bill, keyed on (congress, bill_type, number) as docs/PROJECT_RULES.md specifies.
    bills: dict[tuple, list[dict]] = defaultdict(list)
    for p in data["packages"]:
        congress, btype, number, _ = parse_package_id(p["package_id"])
        bills[(congress, btype, number)].append(p)

    order = list(BILL_TYPES)
    lines = [
        "# AI candidate bills, 119th Congress",
        "",
        f"Generated from {data['source'].split(' (')[0]} on {data['generated_at'][:10]}. "
        f"{len(bills)} bills ({len(data['packages'])} text versions).",
        "",
        "> **These are keyword candidates, not confirmed AI legislation.** A bill is listed if its "
        "text matches a search term; some only mention AI in passing. "
        + (
            f"This is a test sample capped at {data['limit_per_term']} results per term, not the full list."
            if data.get("limit_per_term")
            else "This is the full result set for each term."
        ),
        "",
        "| Bill | Title | Matched terms | Links |",
        "|---|---|---|---|",
    ]
    for (congress, btype, number), versions in sorted(bills.items(), key=lambda kv: (order.index(kv[0][1]), kv[0][2])):
        label, segment = BILL_TYPES[btype]
        terms = sorted({t for v in versions for t in v["matched_terms"]})
        # Later versions (e.g. Senate amendments) can carry a different title, so prefer the earliest stage.
        title = min(versions, key=lambda v: version_rank(v["package_id"]))["title"] or ""
        congress_url = f"https://www.congress.gov/bill/{congress}th-congress/{segment}/{number}"
        version_links = ", ".join(
            f"[{v['package_id'].rsplit(str(number), 1)[1]}](https://www.govinfo.gov/app/details/{v['package_id']})"
            for v in sorted(versions, key=lambda v: v["package_id"])
        )
        title_cell = title.replace("|", "\\|")
        lines.append(
            f"| {label} {number} | {title_cell} | {', '.join(terms)} | "
            f"[Congress.gov]({congress_url}) · GovInfo text: {version_links} |"
        )

    lines += [
        "",
        "Version codes: ih = introduced in House, is = introduced in Senate, rh/rs = reported, "
        "rfs/rfh = referred in the other chamber, pcs/pch = placed on calendar, "
        "eh/es = engrossed (passed one chamber), enr = enrolled (passed both).",
        "",
    ]
    args.out.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Wrote {len(bills)} bills to {args.out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
