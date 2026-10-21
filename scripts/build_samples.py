"""Build the fixed 45-bill sample, the excluded-sections audit sample, and the labeling sheet.

Run after scripts/build_units.py. Settings are in config/unit_rules.yaml (sample).

Outputs:
  data/processed/units/sample_45_bills.csv   45 bills: required bills plus a seeded draw
                                             stratified by tier x size band
  data/processed/units/sample_units.jsonl    the sample's units after per-bill caps (unit_caps)
  data/processed/units/excluded_sample.csv   100 random AI sections that are not units, with reasons
  data/processed/share/labeling_sheet.xlsx   the sample's units with blank columns for two
                                             labelers and code dropdowns (code + title only)

The labeling sheet contains taxonomy code titles (no definitions). Internal use only.

Usage:
    python scripts/build_samples.py
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from export_share_index import links  # noqa: E402
from fetch_candidates import utc_now  # noqa: E402

UNITS = ROOT / "data" / "processed" / "units"
SHARE = ROOT / "data" / "processed" / "share"
FONT = "Arial"
INPUT_FILL = PatternFill("solid", fgColor="FFF5CC")
HEAD_FILL = PatternFill("solid", fgColor="1F4E5F")
EXCEL_CELL_MAX = 32000  # Excel's limit is 32,767 characters per cell


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def pick_sample(bill_set: list[dict], cfg: dict) -> list[dict]:
    """Required bills, then a proportional seeded draw from tier x size-band strata."""
    rng = random.Random(cfg["seed"])
    by_size = sorted(bill_set, key=lambda b: (int(b["total_provisions"]), b["bill"]))
    n = len(by_size)
    band = {b["bill"]: ("small", "medium", "large")[min(2, 3 * i // n)] for i, b in enumerate(by_size)}
    strata = defaultdict(list)
    for b in sorted(bill_set, key=lambda b: b["bill"]):
        strata[(b["tier"], band[b["bill"]])].append(b)

    chosen = {b["bill"]: b for b in bill_set if b["bill"] in cfg["required"]}
    target = cfg["bills"]
    keys = sorted(strata)
    quota = {k: round(target * len(strata[k]) / n) for k in keys}
    while sum(quota.values()) != target:  # fix rounding drift deterministically
        k = max(keys, key=lambda k: len(strata[k])) if sum(quota.values()) < target else max(keys, key=quota.get)
        quota[k] += 1 if sum(quota.values()) < target else -1
    for k in keys:
        have = sum(1 for b in chosen.values() if (b["tier"], band[b["bill"]]) == k)
        pool = [b for b in strata[k] if b["bill"] not in chosen]
        for b in rng.sample(pool, max(0, min(len(pool), quota[k] - have))):
            chosen[b["bill"]] = b
    out = sorted(chosen.values(), key=lambda b: b["bill"])
    for b in out:
        b["size_band"] = band[b["bill"]]
    return out


def write_sample(sample: list[dict], units_by_bill: dict) -> None:
    with (UNITS / "sample_45_bills.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["bill", "package_id", "title", "tier", "size_band", "total_provisions", "units"])
        for b in sample:
            w.writerow([b["bill"], b["package_id"], b["title"], b["tier"], b["size_band"],
                        b["total_provisions"], len(units_by_bill[b["bill"]])])


def write_sample_units(sample: list[dict], units_by_bill: dict) -> None:
    """The sample's units (after caps), one per line: what Phase 3 classifies and labelers label."""
    with (UNITS / "sample_units.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for b in sample:
            for u in units_by_bill[b["bill"]]:
                f.write(json.dumps(u, ensure_ascii=False) + "\n")


def write_excluded_sample(cfg: dict) -> int:
    excluded = read_jsonl(UNITS / "excluded_sections.jsonl")
    rows = random.Random(cfg["seed"]).sample(excluded, min(cfg["excluded_sample_size"], len(excluded)))
    rows.sort(key=lambda e: (e["bill"], e["section_index"]))
    with (UNITS / "excluded_sample.csv").open("w", encoding="utf-8-sig", newline="") as f:
        f.write("# PRELIMINARY, RULE-BASED: AI sections left out of the classification units, for auditing.\n")
        w = csv.writer(f)
        w.writerow(["bill", "package_id", "section", "heading", "reason", "mention_classes", "ai_terms",
                    "snippet", "govinfo_html", "auditor_agrees (yes/no)", "auditor_notes"])
        for e in rows:
            w.writerow([e["bill"], e["package_id"], e["section"], e["heading"], e["reason"],
                        "; ".join(f"{k}: {v}" for k, v in e["classes"].items()), ", ".join(e["ai_terms"]),
                        e["snippet"], links(e["package_id"])[0], "", ""])
    return len(rows)


def write_labeling_sheet(sample: list[dict], units_by_bill: dict, taxonomy: dict) -> int:
    wb = Workbook()
    ws = wb.active
    ws.title = "Instructions"
    lines = [
        ("Labeling sheet: AI provisions in the 45-bill sample", Font(name=FONT, bold=True, size=14)),
        ("Internal use only. Contains taxonomy code titles from the client's confidential taxonomy "
         "(no definitions). Do not share outside the team.", Font(name=FONT, bold=True, color="9C0006")),
        ("", None),
        ("Each row on the 'Units' sheet is one bill section. Read the section text (or open the GovInfo link), "
         "then fill in only the yellow columns for your labeler number. Label independently: don't look at "
         "the other labeler's columns.", Font(name=FONT)),
        ("", None),
        ("Columns to fill (Labeler 1 = L1, Labeler 2 = L2):", Font(name=FONT, bold=True)),
        ("  qualifies: Yes if the section creates, changes, restricts, permits, funds, studies, or directs "
         "action on AI; No for a passing mention.", Font(name=FONT)),
        ("  code 1-3: pick from the dropdown (cluster 'other' codes end in 99). Leave blank if 'qualifies' is No.",
         Font(name=FONT)),
        ("  evidence quote: copy the exact words from the section that support code 1.", Font(name=FONT)),
        ("  confidence: high / medium / low.   watchlist: optional W code.   notes: anything unclear.",
         Font(name=FONT)),
        ("", None),
        ("Example of a filled row (format only; not a real answer key):", Font(name=FONT, bold=True)),
    ]
    for r, (text, font) in enumerate(lines, 1):
        ws.cell(r, 1, text).font = font or Font(name=FONT)
    example = ["qualifies: Yes", "code 1: H02 — (title from dropdown)", "code 2: (blank)",
               'evidence quote: "the Secretary shall establish a pilot program to use artificial intelligence"',
               "confidence: medium", "notes: also funds the program in (c)"]
    for c, v in enumerate(example):
        ws.cell(len(lines) + 1 + c, 1, "  " + v).font = Font(name=FONT, italic=True, color="555555")
    ws.cell(len(lines) + 9, 1, f"Generated {utc_now()[:10]} from data/processed/units (rule-based units, "
                               "preliminary).").font = Font(name=FONT, size=9, color="555555")
    ws.column_dimensions["A"].width = 130

    codes = wb.create_sheet("Codes")
    codes.append(["code", "title", "dropdown label", "kind"])
    entries = ([(t["code"], t["title"], "topic") for t in taxonomy["topics"]]
               + [(o["code"], o["title"], "cluster other") for o in taxonomy["other_codes"]])
    entries.sort(key=lambda e: e[0])
    for code, title, kind in entries:
        codes.append([code, title, f"{code} — {title}", kind])
    w_start = len(entries) + 3
    codes.cell(w_start, 1, "Watchlist").font = Font(name=FONT, bold=True)
    for i, w in enumerate(taxonomy["watchlist"], 1):
        codes.cell(w_start + i, 1, w["code"])
        codes.cell(w_start + i, 2, w["title"])
        codes.cell(w_start + i, 3, f"{w['code']} — {w['title']}")
    for row in codes.iter_rows():
        for cell in row:
            cell.font = Font(name=FONT, bold=cell.row == 1)
    for col, width in zip("ABCD", (8, 70, 78, 14)):
        codes.column_dimensions[col].width = width
    code_range = f"Codes!$C$2:$C${len(entries) + 1}"
    watch_range = f"Codes!$C${w_start + 1}:$C${w_start + len(taxonomy['watchlist'])}"

    us = wb.create_sheet("Units")
    fixed = ["unit_id", "bill", "bill title", "tier", "section", "heading", "why included", "GovInfo HTML",
             "section text"]
    per_labeler = ["qualifies", "code 1", "code 2", "code 3", "evidence quote", "confidence", "watchlist", "notes"]
    headers = fixed + [f"L{n} {h}" for n in (1, 2) for h in per_labeler]
    us.append(headers)
    for c, h in enumerate(headers, 1):
        cell = us.cell(1, c)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    rows = 0
    for b in sample:
        for u in units_by_bill[b["bill"]]:
            text = u["text"]
            if len(text) > EXCEL_CELL_MAX:
                text = text[:EXCEL_CELL_MAX] + " … [truncated: open the GovInfo link for the full section]"
            us.append([u["unit_id"], u["bill"], b["title"], b["tier"], u["section"], u["heading"], u["rule"],
                       links(u["package_id"])[0], text] + [""] * (2 * len(per_labeler)))
            rows += 1
    last = rows + 1
    link_col = fixed.index("GovInfo HTML") + 1
    for r in range(2, last + 1):
        for c in range(1, len(headers) + 1):
            cell = us.cell(r, c)
            cell.font = Font(name=FONT)
            cell.alignment = Alignment(wrap_text=c in (3, 6, 9) or c > len(fixed), vertical="top")
            if c > len(fixed):
                cell.fill = INPUT_FILL
        link = us.cell(r, link_col)
        link.hyperlink, link.value = link.value, "HTML text"
        link.font = Font(name=FONT, color="0563C1", underline="single")

    def col(name: str) -> str:
        return get_column_letter(headers.index(name) + 1)

    validations = [
        (DataValidation(type="list", formula1='"Yes,No"', allow_blank=True), "qualifies"),
        (DataValidation(type="list", formula1='"high,medium,low"', allow_blank=True), "confidence"),
        (DataValidation(type="list", formula1=f"={watch_range}", allow_blank=True), "watchlist"),
    ]
    for dv, field in validations:
        us.add_data_validation(dv)
        for n in (1, 2):
            dv.add(f"{col(f'L{n} {field}')}2:{col(f'L{n} {field}')}{last}")
    dv_codes = DataValidation(type="list", formula1=f"={code_range}", allow_blank=True)
    us.add_data_validation(dv_codes)
    for n in (1, 2):
        for k in (1, 2, 3):
            dv_codes.add(f"{col(f'L{n} code {k}')}2:{col(f'L{n} code {k}')}{last}")

    widths = {"unit_id": 13, "bill": 11, "bill title": 30, "tier": 14, "section": 16, "heading": 30,
              "why included": 11, "GovInfo HTML": 11, "section text": 90}
    for c, h in enumerate(headers, 1):
        width = widths.get(h, 34 if h.endswith(("evidence quote", "notes")) else 22 if "code" in h else 12)
        us.column_dimensions[get_column_letter(c)].width = width
    us.freeze_panes = "B2"
    us.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last}"
    wb.active = wb.sheetnames.index("Units")
    SHARE.mkdir(parents=True, exist_ok=True)
    wb.save(SHARE / "labeling_sheet.xlsx")
    return rows


def main() -> int:
    cfg = yaml.safe_load((ROOT / "config" / "unit_rules.yaml").read_text(encoding="utf-8"))["sample"]
    taxonomy = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    bill_set = list(csv.DictReader((UNITS / "bill_set.csv").open(encoding="utf-8")))
    units_by_bill = defaultdict(list)
    for u in read_jsonl(UNITS / "units.jsonl"):
        units_by_bill[u["bill"]].append(u)

    sample = pick_sample(bill_set, cfg)
    # Per-bill unit caps keep one huge bill (an NDAA) from dominating labeling and model runs.
    for bill, cap in (cfg.get("unit_caps") or {}).items():
        if len(units_by_bill[bill]) > cap:
            # Rank by a seeded hash of the unit ID, so removing one unit doesn't reshuffle the rest.
            rank = lambda u: hashlib.sha1(f"{cfg['seed']}|{u['unit_id']}".encode()).hexdigest()  # noqa: E731
            kept = sorted(units_by_bill[bill], key=rank)[:cap]
            units_by_bill[bill] = sorted(kept, key=lambda u: u["section_index"])
    write_sample_units(sample, units_by_bill)
    write_sample(sample, units_by_bill)
    n_excl = write_excluded_sample(cfg)
    n_rows = write_labeling_sheet(sample, units_by_bill, taxonomy)

    strata = defaultdict(int)
    for b in sample:
        strata[(b["tier"], b["size_band"])] += 1
    print(f"Sample: {len(sample)} bills, {sum(len(units_by_bill[b['bill']]) for b in sample)} units")
    for k in sorted(strata):
        print(f"  {k[0]:<24} {k[1]:<7} {strata[k]:>3}")
    print(f"Required present: {[r for r in cfg['required'] if any(b['bill'] == r for b in sample)]}")
    print(f"excluded_sample.csv: {n_excl} rows; labeling_sheet.xlsx: {n_rows} unit rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
