"""Tag AI provisions of candidate bills with rule-based legal effects. UNCALIBRATED, ILLUSTRATIVE.

For each candidate bill, takes the latest text version (by date), splits it into
provisions, and tags every provision that matches an AI term from config/terms.yaml
using config/legal_effect_lexicon.yaml.

Outputs:
  data/processed/provision_effects.json               every tagged AI provision
  data/processed/legal_effect_top25_UNCALIBRATED.csv  operative AI provisions of the
                                                      top bills by operative AI provision count
and prints the restrictive vs. enabling split across all operative AI provisions.

Usage:
    python scripts/tag_legal_effect.py [--top 25] [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from export_candidates import BILL_TYPES, parse_package_id, version_rank  # noqa: E402
from fetch_candidates import load_terms, utc_now, write_atomic  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.keywords import compile_terms  # noqa: E402
from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse.provisions import provisions  # noqa: E402
from navigator.sources.bulk import RawStore  # noqa: E402
from navigator.tagging.legal_effect import Lexicon, tag  # noqa: E402

DC_DATE = "{http://purl.org/dc/elements/1.1/}date"
DIRECTIONS = ["restrictive", "enabling", "studies", "none"]


def latest_version(versions: list[dict], store: RawStore, raw: Path):
    """Parse each version and return (record, root) for the latest by dc:date, then by stage."""
    parsed = []
    for v in versions:
        rec = store.records[v["package_id"]]
        root = bill_text.parse((raw / rec["path"]).read_bytes())
        parsed.append(((root.findtext(f".//{DC_DATE}") or "", version_rank(v["package_id"])), v, rec, root))
    _, v, rec, root = max(parsed, key=lambda p: p[0])
    return v, rec, root


_W: dict = {}  # per-worker state


def _init_worker(raw: str) -> None:
    _W.update(lexicon=Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml"),
              ai_terms=compile_terms(load_terms(ROOT / "config" / "terms.yaml")),
              raw=Path(raw), store=RawStore(Path(raw)))


def tag_bill(job: tuple) -> dict:
    """Tag the AI provisions of one bill's latest version."""
    (congress, btype, number), versions = job
    v, rec, root = latest_version(versions, _W["store"], _W["raw"])
    tagged = [t for prov in provisions(root) if (t := tag(prov, _W["lexicon"], _W["ai_terms"]))]
    return {
        "bill": f"{BILL_TYPES[btype][0]} {number}",
        "congress": congress,
        "package_id": v["package_id"],
        # Same rule as the export: later versions (e.g. Senate amendments) can carry another title.
        "title": min(versions, key=lambda x: version_rank(x["package_id"]))["title"],
        "source_url": rec["source_url"],
        "content_hash": "sha256:" + rec["sha256"],
        "operative_ai_provisions": sum(t["operative"] for t in tagged),
        "ai_provisions": len(tagged),
        "provisions": tagged,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--top", type=int, default=25, help="bills to export to CSV (default 25)")
    parser.add_argument("--limit", type=int, default=None, help="tag only the first N bills (test runs)")
    parser.add_argument("--raw", type=Path, default=ROOT / "data" / "raw" / "bills")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data" / "processed")
    parser.add_argument("--workers", type=int, default=default_workers(), help="processes (1 = serial)")
    args = parser.parse_args()

    lexicon = Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml")
    candidates = json.loads((args.out_dir / "candidates.json").read_text(encoding="utf-8"))

    bills: dict[tuple, list[dict]] = defaultdict(list)
    for p in candidates["packages"]:
        bills[parse_package_id(p["package_id"])[:3]].append(p)
    keys = sorted(bills, key=lambda k: (list(BILL_TYPES).index(k[1]), k[2]))[: args.limit]

    # One bill per task; results return in input order, so outputs match a serial run.
    results = pmap(tag_bill, [(key, bills[key]) for key in keys], workers=args.workers,
                   initializer=_init_worker, initargs=(str(args.raw),))

    # Rank: operative AI provisions, then all AI provisions, then bill order.
    order = {k: i for i, k in enumerate(keys)}
    ranked = sorted(
        zip(keys, results),
        key=lambda kr: (-kr[1]["operative_ai_provisions"], -kr[1]["ai_provisions"], order[kr[0]]),
    )
    ranked = [r for _, r in ranked]
    for rank, r in enumerate(ranked, 1):
        r["rank"] = rank

    write_atomic(args.out_dir / "provision_effects.json", {
        "label": lexicon.label,
        "generated_at": utc_now(),
        "method": "Rule-based keyword cues (config/legal_effect_lexicon.yaml) on provisions with an AI term "
                  "match (config/terms.yaml); latest text version per candidate bill.",
        "bills": ranked,
    })

    csv_path = args.out_dir / f"legal_effect_top{args.top}_UNCALIBRATED.csv"
    # utf-8-sig so Excel shows em dashes and section signs correctly.
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        f.write(f"# {lexicon.label}\n")
        w = csv.writer(f)
        w.writerow(["rank", "bill", "title", "package_id", "section", "heading", "direction",
                    "effect_words", "quote", "label"])
        for r in ranked[: args.top]:
            for t in r["provisions"]:
                if t["operative"]:
                    words = "; ".join(f"{c}: {', '.join(ws)}" for c, ws in t["effect_words"].items())
                    w.writerow([r["rank"], r["bill"], r["title"], r["package_id"], t["section"],
                                t["heading"], t["direction"], words, t["quote"], "UNCALIBRATED"])

    operative = [t for r in ranked for t in r["provisions"] if t["operative"]]
    counts = Counter(t["direction"] for t in operative)
    re_total = counts["restrictive"] + counts["enabling"]
    print(f"\n*** {lexicon.label} ***\n")
    print(f"Bills tagged: {len(ranked)}; AI provisions: {sum(r['ai_provisions'] for r in ranked)}; "
          f"operative AI provisions: {len(operative)}")
    print(f"\n{'direction':<12} {'count':>6} {'% operative':>12} {'% restr+enabl':>14}")
    for d in DIRECTIONS:
        share = f"{100 * counts[d] / re_total:.1f}%" if d in ("restrictive", "enabling") and re_total else ""
        print(f"{d:<12} {counts[d]:>6} {100 * counts[d] / max(len(operative), 1):>11.1f}% {share:>14}")
    print(f"\nTop {args.top} bills by operative AI provisions:")
    for r in ranked[: args.top]:
        print(f"  {r['rank']:>3}. {r['bill']:<12} {r['operative_ai_provisions']:>4} operative / "
              f"{r['ai_provisions']:>4} AI   {(r['title'] or '')[:60]}")
    print(f"\nSaved provision_effects.json and {csv_path.name} in {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
