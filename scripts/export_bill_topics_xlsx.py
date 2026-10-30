"""Export a run's bill_topics.csv (from rollup_bills.py) as a formatted Excel workbook for the team.

Sheets: "Bill classifications" (one row per bill: final classification, runner-up, other codes,
links) and "How to read" (method and caveats). Contains taxonomy code titles but no definitions:
internal to the team only.

Usage:
    python scripts/export_bill_topics_xlsx.py --run data/processed/taxonomy_sample45 \\
        --out data/processed/share/bill_topics_sample45.xlsx
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from export_share_index import links  # noqa: E402
from fetch_candidates import utc_now  # noqa: E402

FONT = "Arial"
NOTE = ("PRELIMINARY, UNVALIDATED: one classification per bill from a local model (rolled up from section labels). "
        "INTERNAL TO THE TEAM: contains code titles from the client's confidential taxonomy (no definitions).")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    title = {t["code"]: t["title"] for t in tax["topics"] + tax["other_codes"]}
    lines = (args.run / "bill_topics.csv").read_text(encoding="utf-8-sig").splitlines()
    rows = list(csv.DictReader(l for l in lines if not l.startswith("#")))
    stats = json.loads((args.run / "run_stats.json").read_text(encoding="utf-8"))
    pkg = {r["bill"]: r["package_id"] for r in csv.DictReader((ROOT / "data/processed/units/bill_set.csv").open(encoding="utf-8"))}

    wb = Workbook()
    ws = wb.active
    ws.title = "Bill classifications"
    headers = ["Bill", "Title", "Tier", "Final code", "Final topic", "Final cluster", "Sections supporting final code",
               "Runner-up", "Tie with runner-up", "Final code is cross-cutting fallback", "Other codes",
               "AI sections classified", "AI sections in bill", "GovInfo text", "Congress.gov"]
    ncol = len(headers)
    ws.cell(1, 1, NOTE).font = Font(name=FONT, bold=True, color="7A4A00")
    ws.cell(1, 1).fill = PatternFill("solid", fgColor="FFF0D4")
    ws.cell(1, 1).alignment = Alignment(wrap_text=True, vertical="center")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
    ws.row_dimensions[1].height = 32
    ws.cell(2, 1, f"{len(rows)} bills · model {stats['model']['model']} ({stats['model']['quantization']}) · "
                  f"generated {utc_now()[:10]} · see 'How to read' for the method").font = Font(name=FONT, italic=True, size=9, color="555555")
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncol)

    hr = 3
    for c, h in enumerate(headers, 1):
        cell = ws.cell(hr, c, h)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E5F")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[hr].height = 45

    for r, row in enumerate(rows, hr + 1):
        runner = row["runner_up"]
        others = [c.strip() for c in row["secondary_codes"].split(";") if c.strip() and c.strip() != runner]
        html_url, _, congress_url = links(pkg[row["bill"]])
        values = [row["bill"], row["title"], row["tier"], row["primary_code"] or "—",
                  row["primary_topic"], row["primary_cluster"], int(row["primary_sections"] or 0),
                  f"{runner} {title[runner]}" if runner else "", "yes" if row["tie_with_runner_up"] else "",
                  "yes" if row["primary_is_cross_cutting_fallback"] else "",
                  "; ".join(f"{c} {title[c]}" for c in others),
                  int(row["units_classified"]), int(row["units_in_bill"]), "HTML text", "Congress.gov"]
        for c, v in enumerate(values, 1):
            cell = ws.cell(r, c, v)
            cell.font = Font(name=FONT)
            cell.alignment = Alignment(wrap_text=headers[c - 1] in ("Title", "Final topic", "Runner-up", "Other codes"),
                                       vertical="top")
        if not row["primary_code"]:
            for c in range(1, ncol + 1):
                ws.cell(r, c).fill = PatternFill("solid", fgColor="F2F2F2")
        if row["tie_with_runner_up"]:
            ws.cell(r, headers.index("Tie with runner-up") + 1).fill = PatternFill("solid", fgColor="FFF5CC")
        for col, url in ((headers.index("GovInfo text") + 1, html_url), (headers.index("Congress.gov") + 1, congress_url)):
            ws.cell(r, col).hyperlink = url
            ws.cell(r, col).font = Font(name=FONT, color="0563C1", underline="single")

    widths = [11, 42, 20, 9, 38, 30, 12, 38, 9, 12, 60, 10, 10, 11, 12]
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(hr + 1, 2)
    ws.auto_filter.ref = f"A{hr}:{get_column_letter(ncol)}{hr + len(rows)}"

    how = wb.create_sheet("How to read")
    text = [
        ("How these classifications were made", True),
        ("1. Each bill's AI sections were classified by a local model (no external services) against the client "
         "taxonomy: first the cluster, then topic codes within it, each with a verbatim quote from the section.", False),
        ("2. Labels were accepted only if the code fits the cluster and the quote appears word for word in the section.", False),
        ("3. Final code = the code supported by the most sections. Ties go to the code with more high-confidence "
         "labels, then more support from each section's main cluster, then code order.", False),
        ("4. Cluster A topics (governance bodies, audits, monitoring, enforcement) apply alongside sector topics. "
         "When they come only from the cross-cutting check, they can be the final code only if the bill has no other code.", False),
        ("", False),
        ("Columns", True),
        ("Runner-up: the next code in the ranking. Tie with runner-up = 'yes' means the evidence couldn't separate the "
         "two (highlighted); the final pick is then arbitrary.", False),
        ("Other codes: every other accepted code for the bill. AI sections classified vs in bill: large bills may be "
         "sampled (e.g. S. 2296: 10 of 39).", False),
        ("Grey rows: no accepted label (the model's labels for those sections were all rejected or unsupported).", False),
        ("", False),
        ("Caveats", True),
        ("These are unvalidated. In spot checks roughly half of the final codes look right; common errors are a "
         "plausible but wrong cluster (e.g. a scams bill coded as elections). Please flag disagreements: they become "
         "the gold labels used to measure accuracy.", False),
        ("Do not share outside the team: code titles come from the client's confidential taxonomy.", False),
    ]
    for r, (t, bold) in enumerate(text, 1):
        cell = how.cell(r, 1, t)
        cell.font = Font(name=FONT, bold=bold, size=12 if bold else 10)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    how.column_dimensions["A"].width = 120

    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)
    print(f"{len(rows)} bills -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
