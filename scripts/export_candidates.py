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
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# GovInfo bill type code -> Congress.gov URL segment.
BILL_TYPES = {
    "hr": ("H.R.", "house-bill"),
    "s": ("S.", "senate-bill"),
    "hres": ("H.Res.", "house-resolution"),
    "sres": ("S.Res.", "senate-resolution"),
    "hjres": ("H.J.Res.", "house-joint-resolution"),
    "sjres": ("S.J.Res.", "senate-joint-resolution"),
    "hconres": ("H.Con.Res.", "house-concurrent-resolution"),
    "sconres": ("S.Con.Res.", "senate-concurrent-resolution"),
}

# e.g. BILLS-119hr10210ih -> congress 119, type hr, number 10210, version ih
# Version codes are letters, occasionally followed by digits and letters (e.g. "eh1s").
PACKAGE_RE = re.compile(r"^BILLS-(\d+)([a-z]+?)(\d+)([a-z][a-z0-9]*)$")


def parse_package_id(pid: str) -> tuple[int, str, int, str]:
    m = PACKAGE_RE.match(pid)
    if not m or m.group(2) not in BILL_TYPES:
        raise ValueError(f"unrecognized package ID: {pid}")
    return int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)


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

    # Group versions by bill, keyed on (congress, bill_type, number) as CLAUDE.md specifies.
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
