"""Roll section-level taxonomy labels up to one final classification per bill. PRELIMINARY, UNVALIDATED.

Each bill gets one primary code. Candidates are the bill's accepted codes, ranked by:
  1. sections supporting the code (most first)
  2. high-confidence labels for it
  3. sections where its cluster was stage 1's main cluster
  4. code (stable order)
Cross-cutting labels (cluster A codes that came only from the cross-cutting check) can't be
primary unless the bill has no other codes: cluster A applies alongside sector topics and would
otherwise win on volume. The runner-up and a tie flag are kept so reviewers can see close calls;
every other accepted code is listed as secondary.

Output: <run dir>/bill_topics.csv (code + title only; no taxonomy definitions). It contains
taxonomy titles, so it is for internal use.

Usage:
    python scripts/rollup_bills.py --run data/processed/taxonomy_sample45 \\
        --units data/processed/units/sample45_v2_units.jsonl
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def rollup(labels: list[dict], main_cluster: dict[str, str]) -> dict[str, dict]:
    """bill -> primary code, runner-up, tie flag, secondary codes, and per-code evidence counts."""
    support: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    high: dict[str, Counter] = defaultdict(Counter)
    main: dict[str, Counter] = defaultdict(Counter)
    sector: dict[str, set] = defaultdict(set)  # codes with at least one label not from the cross-cutting check
    for lab in labels:
        if lab["status"] != "accepted":
            continue
        b, c = lab["bill"], lab["code"]
        support[b][c].add(lab["unit_id"])
        high[b][c] += lab.get("confidence") == "high"
        main[b][c] += main_cluster.get(lab["unit_id"]) == lab["cluster"]
        if lab.get("via") != "cross_cutting":
            sector[b].add(c)
    out = {}
    for b, codes in support.items():
        key = lambda c: (-len(codes[c]), -high[b][c], -main[b][c], c)  # noqa: E731
        ranked = sorted(codes, key=key)
        eligible = [c for c in ranked if c in sector[b]] or ranked  # fix 1: cross-cutting only as a fallback
        primary = eligible[0]
        runner = eligible[1] if len(eligible) > 1 else ""
        out[b] = {
            "primary": primary, "runner_up": runner,
            "tie": bool(runner) and key(primary)[:3] == key(runner)[:3],
            "fallback_cross_cutting": primary not in sector[b],
            "secondary": [c for c in ranked if c != primary],
            "support": {c: len(codes[c]) for c in ranked}, "high": dict(high[b]),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=Path, required=True, help="classification output folder")
    parser.add_argument("--units", type=Path, required=True, help="units file the run classified")
    args = parser.parse_args()

    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    title = {t["code"]: t["title"] for t in tax["topics"] + tax["other_codes"]}
    cluster_title = {c["code"]: c["title"] for c in tax["clusters"]}
    labels = [json.loads(l) for l in (args.run / "labels.jsonl").open(encoding="utf-8")]
    stage1 = [json.loads(l) for l in (args.run / "stage1.jsonl").open(encoding="utf-8")]
    run_units = [json.loads(l) for l in args.units.open(encoding="utf-8")]
    all_units = Counter(json.loads(l)["bill"] for l in (ROOT / "data/processed/units/units.jsonl").open(encoding="utf-8"))
    bills = {r["bill"]: r for r in csv.DictReader((ROOT / "data/processed/units/bill_set.csv").open(encoding="utf-8"))}
    main_cluster = {}
    for r in stage1:
        clusters = (r.get("retry") or {}).get("clusters") or r["clusters"] if r["qualifies"] else []
        if clusters:
            main_cluster[r["unit_id"]] = clusters[0]
    classified = Counter(u["bill"] for u in run_units)
    roll = rollup(labels, main_cluster)

    order = list(dict.fromkeys(u["bill"] for u in run_units))
    out = args.run / "bill_topics.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        f.write("# PRELIMINARY, UNVALIDATED: one local-model classification per bill, rolled up from sections. "
                "Internal: contains taxonomy titles.\n")
        w = csv.writer(f)
        w.writerow(["bill", "title", "tier", "units_in_bill", "units_classified",
                    "primary_code", "primary_topic", "primary_cluster", "primary_sections",
                    "runner_up", "tie_with_runner_up", "primary_is_cross_cutting_fallback",
                    "secondary_codes", "support (sections per code)"])
        for b in order:
            r = roll.get(b)
            if r is None:
                w.writerow([b, bills[b]["title"], bills[b]["tier"], all_units[b], classified[b],
                            "", "no accepted label", "", 0, "", "", "", "", ""])
                continue
            p = r["primary"]
            w.writerow([b, bills[b]["title"], bills[b]["tier"], all_units[b], classified[b],
                        p, title[p], f"{p[0]} {cluster_title[p[0]]}", r["support"][p],
                        r["runner_up"], "yes" if r["tie"] else "", "yes" if r["fallback_cross_cutting"] else "",
                        "; ".join(r["secondary"]), "; ".join(f"{c}:{n}" for c, n in r["support"].items())])
    print(f"{len(order)} bills -> {out}")
    print(f"with a primary code: {sum(1 for b in order if b in roll)}; no accepted label: "
          f"{[b for b in order if b not in roll]}")
    print(f"ties with runner-up: {[b for b in order if roll.get(b, {}).get('tie')]}")
    print(f"cross-cutting fallback as primary: {[b for b in order if roll.get(b, {}).get('fallback_cross_cutting')]}")
    print("primary cluster counts:", dict(sorted(Counter(roll[b]['primary'][0] for b in order if b in roll).items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
