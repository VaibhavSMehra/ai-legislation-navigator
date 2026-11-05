"""The evaluation table: every evaluation question, whether it passes its demo-sheet check today in
each chat mode, and how each saved run answered it (seconds, bills cited, how the answer was
written). One Excel workbook, data/eval/evaluation.xlsx:

  Questions   one row per question: today's pass / expected failure (with the reason) in rules and
              conversational mode, then per run its seconds, number of bills, first bills and
              narration ("provider" = written from the facts, "fallback" = templates)
  Summary     per run: answers, median and slowest seconds, share under the 15-second target,
              answers citing at least one bill; per mode: questions passing today
  Runs        where each run came from (file, mode, when, graph)

Pass/fail comes from a JUnit XML file of the demo sheet (pytest --junitxml), so it is exactly what
the tests decide; questions without a demo-sheet test (X1-X5, the extra checks) show "-".

    python -m pytest tests/test_demo_sheet.py --junitxml data/eval/demo_sheet.xml
    python scripts/eval_table.py --junit data/eval/demo_sheet.xml \\
        --run "Rules (before chat-v2)=data/eval/baseline.json" \\
        --run "Conversational, step 1=data/eval/step1_conversational.json" \\
        --run "Conversational, now=data/eval/step8_conversational.json"
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "eval" / "evaluation.xlsx"
TARGET_SECONDS = 15
FILL = {"pass": PatternFill("solid", fgColor="D9F2E3"), "expected failure": PatternFill("solid", fgColor="FCEBD7"),
        "FAIL": PatternFill("solid", fgColor="F8D3D3"), "skipped": PatternFill("solid", fgColor="EEEEEE")}
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="3B4252")


def demo_results(path: Path | None) -> dict[tuple[str, str], tuple[str, str]]:
    """(question id, mode) -> (result, reason) from a pytest JUnit XML of tests/test_demo_sheet.py."""
    if not path:
        return {}
    out = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        m = re.match(r"test_([A-Z]\d+)_.*\[(rules|conversational)\]", case.get("name", ""))
        if not m:
            continue
        skipped, failed = case.find("skipped"), case.find("failure") if case.find("failure") is not None else case.find("error")
        if failed is not None:
            res, why = "FAIL", (failed.get("message") or "")[:200]
        elif skipped is not None and "xfail" in (skipped.get("type") or "") + (skipped.get("message") or ""):
            res, why = "expected failure", re.sub(r"^.*?xfail:?\s*", "", skipped.get("message") or "")
        elif skipped is not None:
            res, why = "skipped", skipped.get("message") or ""
        else:
            res, why = "pass", ""
        out[(m[1], m[2])] = (res, why)
    return out


def load_run(spec: str) -> tuple[str, dict]:
    label, _, path = spec.partition("=")
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return label.strip(), {**data, "_file": path, "_by": {a["id"]: a for a in data["answers"]}}


def _header(ws, cells: list[str]) -> None:
    ws.append(cells)
    for c in ws[ws.max_row]:
        c.font, c.fill, c.alignment = HEAD, HEAD_FILL, Alignment(wrap_text=True, vertical="top")


def build(runs: list[tuple[str, dict]], results: dict, out: Path = OUT) -> Path:
    ids = list(dict.fromkeys(a["id"] for _, r in runs for a in r["answers"]))
    question = {a["id"]: a["question"] for _, r in runs for a in r["answers"]}
    wb = Workbook()
    ws = wb.active
    ws.title = "Questions"
    head = ["ID", "Question", "Rules today", "Conversational today", "Why it fails (expected)"]
    for label, _ in runs:
        head += [f"{label}: seconds", f"{label}: bills", f"{label}: first bills", f"{label}: written by"]
    _header(ws, head)
    for qid in ids:
        rules, conv = results.get((qid, "rules"), ("-", "")), results.get((qid, "conversational"), ("-", ""))
        why = "; ".join(dict.fromkeys(w for res, w in (rules, conv) if res == "expected failure" and w))
        row = [qid, question[qid], rules[0], conv[0], why]
        for _, r in runs:
            a = r["_by"].get(qid)
            if a is None:
                row += ["", "", "", ""]
                continue
            bills = a.get("bills_cited") or []
            row += [a.get("seconds"), len(bills), ", ".join(bills[:3]), "error" if a.get("error") else a.get("narration") or ""]
        ws.append(row)
        for k in (3, 4):
            c = ws.cell(ws.max_row, k)
            c.fill = FILL.get(c.value, PatternFill())
    widths = [6, 48, 14, 14, 50] + [11, 8, 40, 12] * len(runs)
    for k, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(k)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "C2"

    s = wb.create_sheet("Summary")
    _header(s, ["Run", "Mode", "Answers", "Median seconds", "Slowest seconds", f"Under {TARGET_SECONDS} s",
                "Citing a bill", "Errors"])
    for label, r in runs:
        secs = [a["seconds"] for a in r["answers"] if a.get("seconds") is not None and not a.get("error")]
        n = len(r["answers"])
        s.append([label, r.get("chat_mode", "rules"), n, round(statistics.median(secs), 1) if secs else None,
                  max(secs) if secs else None, f"{sum(x < TARGET_SECONDS for x in secs)} of {len(secs)}",
                  f"{sum(bool(a.get('bills_cited')) for a in r['answers'])} of {n}",
                  sum(bool(a.get("error")) for a in r["answers"])])
    s.append([])
    _header(s, ["Demo sheet today", "Mode", "Pass", "Expected failure", "FAIL", "Skipped"])
    for mode in ("rules", "conversational"):
        got = [res for (q, m), (res, _) in results.items() if m == mode]
        if got:
            s.append(["tests/test_demo_sheet.py", mode, got.count("pass"), got.count("expected failure"),
                      got.count("FAIL"), got.count("skipped")])
    for k, w in enumerate([30, 15, 10, 15, 15, 14, 14, 8], 1):
        s.column_dimensions[get_column_letter(k)].width = w

    m = wb.create_sheet("Runs")
    _header(m, ["Run", "File", "Mode", "Generated", "Graph", "Bills loaded"])
    for label, r in runs:
        g = r.get("graph") or {}
        m.append([label, r["_file"], r.get("chat_mode", "rules"), r.get("generated_at"),
                  g.get("file") if isinstance(g, dict) else str(g), (g.get("bills") if isinstance(g, dict) else None)
                  or r.get("bills_loaded")])
    for k, w in enumerate([30, 40, 15, 26, 18, 12], 1):
        m.column_dimensions[get_column_letter(k)].width = w
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", action="append", required=True, help='"Label=path/to/run.json" (repeat; oldest first)')
    ap.add_argument("--junit", type=Path, help="pytest --junitxml output of tests/test_demo_sheet.py")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    runs = [load_run(spec) for spec in args.run]
    results = demo_results(args.junit)
    path = build(runs, results, args.out)
    for label, r in runs:
        secs = sorted(a["seconds"] for a in r["answers"] if a.get("seconds") is not None and not a.get("error"))
        print(f"{label:34} {len(r['answers']):3} answers, median {statistics.median(secs):5.1f} s, "
              f"{sum(x < TARGET_SECONDS for x in secs)}/{len(secs)} under {TARGET_SECONDS} s")
    for mode in ("rules", "conversational"):
        got = [res for (q, m), (res, _) in results.items() if m == mode]
        if got:
            print(f"demo sheet, {mode:14} {got.count('pass')} pass, {got.count('expected failure')} expected failures, "
                  f"{got.count('FAIL')} FAIL")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
