"""Export a shareable Excel index of AI bills for teammates.

One row per bill tiered "core AI bill" or "qualifying AI provision" in the demo output
(data/processed/demo/bills.csv), using the same text version the demo used. Each row
links to the GovInfo HTML and PDF text and the Congress.gov page.

Contains no taxonomy text. Tiers are preliminary, rule-based, and unvalidated.

Usage:
    python scripts/export_share_index.py
"""

from __future__ import annotations

import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from export_candidates import BILL_TYPES, parse_package_id  # noqa: E402
from fetch_candidates import utc_now  # noqa: E402

DEMO = ROOT / "data" / "processed" / "demo"
OUT = ROOT / "data" / "processed" / "share" / "relevant_bills_index.xlsx"
NOTE = "Tiers are preliminary, rule-based, and unvalidated."
TIERS = ["core AI bill", "qualifying AI provision"]
MEASURE_TYPES = {
    "hr": "House bill", "s": "Senate bill", "hres": "House resolution", "sres": "Senate resolution",
    "hjres": "House joint resolution", "sjres": "Senate joint resolution",
    "hconres": "House concurrent resolution", "sconres": "Senate concurrent resolution",
}
FONT = "Arial"


def read_csv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return list(csv.DictReader(l for l in lines if not l.startswith("#")))


def links(package_id: str) -> tuple[str, str, str]:
    congress, btype, number, _ = parse_package_id(package_id)
    slug = BILL_TYPES[btype][1]
    return (
        f"https://www.govinfo.gov/content/pkg/{package_id}/html/{package_id}.htm",
        f"https://www.govinfo.gov/content/pkg/{package_id}/pdf/{package_id}.pdf",
        f"https://www.congress.gov/bill/{congress}th-congress/{slug}/{number}",
    )


def build_rows() -> list[dict]:
    terms = defaultdict(set)
    for m in read_csv(DEMO / "mentions.csv"):
        terms[m["bill"]].update(t.strip() for t in m["matched_terms"].split(","))

    type_order = list(BILL_TYPES)
    rows = []
    for b in read_csv(DEMO / "bills.csv"):
        if b["tier"] not in TIERS:
            continue
        _, btype, number, version = parse_package_id(b["package_id"])
        html_url, pdf_url, congress_url = links(b["package_id"])
        rows.append({
            "Bill": b["bill"], "Title": b["title"], "Measure type": MEASURE_TYPES[btype],
            "Latest version": version, "Tier": b["tier"], "AI mentions": int(b["ai_mentions"]),
            "Operative AI mentions": int(b["operative_ai_mentions"]), "AI share of provisions": float(b["ai_share"]),
            "Matched terms": ", ".join(sorted(terms[b["bill"]], key=str.lower)),
            "GovInfo HTML": html_url, "GovInfo PDF": pdf_url, "Congress.gov": congress_url,
            "_sort": (TIERS.index(b["tier"]), -int(b["operative_ai_mentions"]), type_order.index(btype), number),
        })
    return sorted(rows, key=lambda r: r["_sort"])


def write_workbook(rows: list[dict]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "AI bills"
    headers = [h for h in rows[0] if not h.startswith("_")]
    link_cols = {"GovInfo HTML", "GovInfo PDF", "Congress.gov"}
    widths = {"Bill": 13, "Title": 60, "Measure type": 24, "Latest version": 10, "Tier": 22, "AI mentions": 11,
              "Operative AI mentions": 13, "AI share of provisions": 13, "Matched terms": 34,
              "GovInfo HTML": 14, "GovInfo PDF": 13, "Congress.gov": 14}

    # Row 1: the note, spanning the table. Row 3: header. Data from row 4.
    ws.cell(1, 1, NOTE).font = Font(name=FONT, bold=True, size=12, color="7A4A00")
    ws.cell(1, 1).fill = PatternFill("solid", fgColor="FFF0D4")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws.cell(2, 1, f"119th Congress · {len(rows)} bills · source: GovInfo bulk data · generated {utc_now()[:10]} · "
                  "AI share = provisions with an AI mention ÷ all provisions in the version listed")
    ws.cell(2, 1).font = Font(name=FONT, italic=True, size=9, color="555555")
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))

    header_row = 3
    for c, h in enumerate(headers, 1):
        cell = ws.cell(header_row, c, h)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E5F")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(c)].width = widths[h]

    link_labels = {"GovInfo HTML": "HTML text", "GovInfo PDF": "PDF", "Congress.gov": "Congress.gov"}
    for r, row in enumerate(rows, header_row + 1):
        for c, h in enumerate(headers, 1):
            value = row[h]
            if h in link_cols:
                cell = ws.cell(r, c, link_labels[h])
                cell.hyperlink = value
                cell.font = Font(name=FONT, color="0563C1", underline="single")
            else:
                cell = ws.cell(r, c, value)
                cell.font = Font(name=FONT)
            if h == "AI share of provisions":
                cell.number_format = "0.0%"
            if h in ("Title", "Matched terms"):
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            else:
                cell.alignment = Alignment(vertical="top")

    last = header_row + len(rows)
    ws.freeze_panes = ws.cell(header_row + 1, 1)  # header and note stay visible
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{last}"
    ws.row_dimensions[header_row].height = 32

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)


def main() -> int:
    rows = build_rows()
    write_workbook(rows)
    counts = Counter(r["Tier"] for r in rows)
    for t in TIERS:
        print(f"{t:<26} {counts[t]:>4}")
    print(f"{'total':<26} {len(rows):>4}")
    print(f"Saved {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
