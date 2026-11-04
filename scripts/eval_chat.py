"""Ask the evaluation questions of a running Navigator and save the answers.

The questions are every question in tests/test_demo_sheet.py (read from the test file, so the two
never drift apart) plus a few conversation checks; "What about Texas?" is asked right after the
question before it, as a follow-up. Each answer is saved with its text, the bills it cites (in the
order cited) and the seconds it took over HTTP, as the user would wait for it.

    python scripts/eval_chat.py --out data/eval/baseline.json [--url http://localhost:8000]

The app is queried over HTTP rather than loaded here: the graph takes 3-4 GB and the laptop
can't hold two copies. Which mode answers (rules or conversational) is the server's setting;
it's recorded from /api/meta.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
SHEET = ROOT / "tests" / "test_demo_sheet.py"
EXTRA = [
    ("X1", "Compare California and Texas AI laws", False),
    ("X2", "What about Texas?", True),  # follow-up to X1
    ("X3", "Tell me about Hawaii bills", False),
    ("X4", "Compare CA SB 574 and H.R. 9715", False),
    ("X5", "What AI bills have had action since July 1, 2026?", False),
]


def sheet_questions() -> list[tuple[str, str, bool]]:
    """(test id, question, follow-up?) for each test_<ID>_... in the demo sheet: its first ask(...)."""
    out = []
    for fn in ast.parse(SHEET.read_text(encoding="utf-8")).body:
        if not (isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")):
            continue
        call = next((n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "ask"), None)
        if call and len(call.args) == 2 and isinstance(call.args[1], ast.Constant):
            out.append((fn.name.split("_")[1], call.args[1].value, False))
    return out


def answer_text(r: dict) -> str:
    parts = list(r.get("findings") or []) + [s["text"] for s in r.get("sentences", [])]
    parts += list(r.get("notes") or []) + [r.get("follow_up") or ""]
    return "\n".join(p for p in parts if p)


def bills_cited(r: dict) -> list[str]:
    cites = r.get("citations") or {}
    order = [pid for s in r.get("sentences", []) for pid in s.get("cites", [])] + list(cites)
    return list(dict.fromkeys(cites[p]["bill_id"] for p in order if p in cites and cites[p].get("bill_id")))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--url", default="http://localhost:8000")
    args = ap.parse_args(argv)
    s = requests.Session()
    meta = s.get(f"{args.url}/api/meta", timeout=60).json()
    health = s.get(f"{args.url}/api/health", timeout=60).json()
    rows, history = [], []
    for qid, q, follow in sheet_questions() + EXTRA:
        history = history if follow else []
        body = {"question": q, "history": history[-3:]}
        t = time.perf_counter()
        resp = s.post(f"{args.url}/api/ask", json=body, timeout=300)
        secs = round(time.perf_counter() - t, 2)
        if resp.status_code != 200:
            rows.append({"id": qid, "question": q, "follow_up_of": rows[-1]["id"] if follow else None,
                         "error": f"HTTP {resp.status_code}: {resp.text[:200]}", "seconds": secs})
            print(f"{qid:4} ERROR {resp.status_code} {secs:6.1f}s  {q}", flush=True)
            continue
        r = resp.json()
        row = {"id": qid, "question": q, "follow_up_of": rows[-1]["id"] if follow else None,
               "type": r.get("type"), "route": {k: r["route"].get(k) for k in ("type", "subject", "subject_shown",
                                                                               "jurisdictions", "bills", "bill_id", "status", "window")
                                                if k in r.get("route", {})},
               "narration": r.get("narration"), "answer": answer_text(r), "bills_cited": bills_cited(r),
               "seconds": secs}
        rows.append(row)
        history.append(r.get("turn") or {"question": q, "plan": {}, "bills": row["bills_cited"]})
        print(f"{qid:4} {row['type'] or '?':10} {len(row['bills_cited']):3} bills {secs:6.1f}s  {q}", flush=True)
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "url": args.url,
           "provider": meta.get("provider"), "chat_mode": meta.get("chat_mode", "rules"),
           "graph": health.get("graph"), "bills_loaded": health.get("bills"), "answers": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({len(rows)} answers)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
