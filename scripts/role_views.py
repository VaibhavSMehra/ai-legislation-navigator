"""How different the four role views are: ask the running app about the same bills as each role
and measure word overlap between every pair of roles.

    python scripts/role_views.py --label before          # data/eval/roles/before.json
    python scripts/role_views.py --label after
    python scripts/role_views.py --compare before after  # the before/after table, paste-ready

Each bill is asked as the screens' "Ask about it" link asks it ("Tell me about <bill>"), once per
role, over HTTP (/api/ask), so this measures exactly what a reader sees. Overlap is the Jaccard
index of the answers' content words (stopwords and the bill's own name removed): 1.0 means the
same words, 0 means none shared. A pair at or above SAME (0.8) "says essentially the same thing".
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import time
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "eval" / "roles"
ROLES = {"aaa": "AAA staff", "arbitrator": "Arbitrator", "lawyer": "Lawyer", "aide": "Legal aid"}
ANSWER_PROFILE = {"aaa": "gr", "lawyer": "legal", "arbitrator": "legal", "aide": "legal"}  # as navigator.js sends
SAME = 0.8
# 20 bills: 5 federal, 3 California, and 12 other states from large to small (all AI-focused, 2-12 sections).
BILLS = [
    ("us-fed/119/hr/9715", "H.R. 9715"), ("us-fed/119/s/3952", "S. 3952"), ("us-fed/119/hr/5511", "H.R. 5511"),
    ("us-fed/119/s/5117", "S. 5117"), ("us-fed/119/s/4855", "S. 4855"),
    ("us-ca/2025-2026/sb/53", "CA SB 53"), ("us-ca/2025-2026/sb/1000", "CA SB 1000"), ("us-ca/2025-2026/ab/1979", "CA AB 1979"),
    ("us-co/2026-2026/sb/189", "CO SB 189"), ("us-ny/2025-2026/a/433", "NY A 00433"), ("us-tx/2025-2026/hb/149", "TX HB 149"),
    ("us-il/2025-2026/sb/3368", "IL SB 3368"), ("us-ut/2026-2026/hb/320", "UT HB 0320"), ("us-va/2026-2026/hb/635", "VA HB 635"),
    ("us-vt/2025-2026/s/23", "VT S 0023"), ("us-ri/2026-2026/h/7349", "RI H 7349"), ("us-mt/2025-2025/sb/212", "MT SB 212"),
    ("us-me/2025-2026/ld/2082", "ME LD 2082"), ("us-sd/2026-2026/sb/168", "SD SB 168"), ("us-wy/2026-2026/hb/102", "WY HB 0102"),
]
STOP = set("""a an and are as at be been by can could do does for from had has have if in into is it its may might
must not of on or that the their them there these they this those to under was were which who will with would
would also any each other such than then so only more most some all no nor per via about over after before
bill bills act section sections""".split())


def words(text: str, drop: set[str]) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z\-']+", text.lower()) if w not in STOP and w not in drop and len(w) > 2}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def run(url: str, label: str) -> Path:
    out, client = [], httpx.Client(base_url=url, timeout=300)
    for bid, name in BILLS:
        row = {"bill_id": bid, "bill": name, "roles": {}}
        for role in ROLES:
            q = f"Tell me about {name}"
            t = time.perf_counter()
            r = client.post("/api/ask", json={"question": q, "profile": ANSWER_PROFILE[role], "role": role}).json()
            row["roles"][role] = {"text": " ".join(s["text"] for s in r.get("sentences", [])),
                                  "narration": r.get("narration"), "seconds": round(time.perf_counter() - t, 1),
                                  "cited": sorted({c for s in r.get("sentences", []) for c in s["cites"]})}
            print(f"{name:12} {ROLES[role]:11} {row['roles'][role]['seconds']:5.1f}s  {row['roles'][role]['text'][:90]}", flush=True)
        out.append(row)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{label}.json"
    path.write_text(json.dumps({"label": label, "at": time.strftime("%Y-%m-%d %H:%M"), "bills": out}, indent=1), encoding="utf-8")
    return path


def measure(data: dict) -> dict:
    pairs = list(itertools.combinations(ROLES, 2))
    per_pair, flagged, rows = {p: [] for p in pairs}, [], []
    role_words = {r: Counter() for r in ROLES}
    for b in data["bills"]:
        drop = words(b["bill"], set())
        ws = {r: words(b["roles"][r]["text"], drop) for r in ROLES}
        for r in ROLES:
            role_words[r].update(ws[r])
        scores = {p: jaccard(ws[p[0]], ws[p[1]]) for p in pairs}
        for p, s in scores.items():
            per_pair[p].append(s)
        same = [p for p, s in scores.items() if s >= SAME]
        if same:
            flagged.append((b["bill"], same))
        rows.append((b["bill"], scores))
    # what each role says that the others say least: words used for >= 3 bills, ranked by this role's share
    emphasis = {}
    for r in ROLES:
        others = sum((role_words[o] for o in ROLES if o != r), Counter())
        ranked = sorted((w for w, n in role_words[r].items() if n >= 3),
                        key=lambda w: (role_words[r][w] / (1 + others[w] / 3), role_words[r][w]), reverse=True)
        emphasis[r] = ranked[:8]
    return {"pairs": {p: sum(v) / len(v) for p, v in per_pair.items()}, "flagged": flagged, "rows": rows, "emphasis": emphasis}


def compare(labels: list[str]) -> str:
    ms = {lb: measure(json.loads((OUT / f"{lb}.json").read_text(encoding="utf-8"))) for lb in labels}
    lines = ["Role views: word overlap between each pair of roles (20 bills, mean Jaccard; 1.0 = same words)", ""]
    lines.append("| Pair | " + " | ".join(labels) + " |")
    lines.append("|---|" + "---|" * len(labels))
    for p in itertools.combinations(ROLES, 2):
        lines.append(f"| {ROLES[p[0]]} vs {ROLES[p[1]]} | " + " | ".join(f"{ms[lb]['pairs'][p]:.2f}" for lb in labels) + " |")
    lines.append("")
    for lb in labels:
        f = ms[lb]["flagged"]
        lines.append(f"{lb}: {len(f)} of 20 bills have 2+ roles saying essentially the same thing (overlap >= {SAME})")
        for bill, same in f:
            lines.append(f"  - {bill}: " + ", ".join(f"{ROLES[a]} = {ROLES[b]}" for a, b in same))
    lines.append("")
    for lb in labels:
        lines.append(f"{lb}: words each role uses most, relative to the other roles")
        for r in ROLES:
            lines.append(f"  - {ROLES[r]}: {', '.join(ms[lb]['emphasis'][r]) or '(nothing distinctive)'}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8001")
    ap.add_argument("--label")
    ap.add_argument("--compare", nargs="+")
    args = ap.parse_args()
    if args.label:
        print(run(args.url, args.label))
    if args.compare:
        text = compare(args.compare)
        (OUT / f"compare-{'-'.join(args.compare)}.md").write_text(text + "\n", encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()
