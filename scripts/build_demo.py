"""Build the AI-mention demo: per-mention classification, preliminary bill tiers, and a report.

PRELIMINARY, RULE-BASED, UNCALIBRATED. Keyword rules only; no LLM calls.

For each candidate bill, takes one text version (config/demo_rules.yaml: version_rank,
ties to the latest date), finds every AI mention in the body, classifies it
(src/navigator/tagging/mentions.py), and assigns a preliminary tier.

Outputs in data/processed/demo/:
  mentions.csv, bills.csv, top_ai_focused.csv, buried_ai.csv,
  competing_interpretations.csv, demo_report.html

Usage:
    python scripts/build_demo.py [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from export_candidates import BILL_TYPES, parse_package_id, version_rank as stage_rank  # noqa: E402
from fetch_candidates import load_terms, utc_now  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.keywords import compile_terms  # noqa: E402
from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse.provisions import provisions  # noqa: E402
from navigator.sources.bulk import RawStore  # noqa: E402
from navigator.tagging.legal_effect import Lexicon  # noqa: E402
from navigator.tagging.mentions import MentionFinder, tier  # noqa: E402

DC_DATE = "{http://purl.org/dc/elements/1.1/}date"
TIERS = ["core AI bill", "qualifying AI provision", "passing mention", "needs review", "no AI in latest text"]
CLASSES = ["operative", "definitional", "non_binding", "list_mention", "competing_interpretations", "other"]
DIRECTIONS = ["restrictive", "enabling", "studies", "other"]


def pick_version(versions: list[dict], store: RawStore, raw: Path, ranks: dict[str, int]):
    """Highest-ranked version code; ties go to the latest date. Returns (package_id, record, root)."""
    best = None
    for v in versions:
        pid = v["package_id"]
        rec = store.records[pid]
        root = bill_text.parse((raw / rec["path"]).read_bytes())
        key = (ranks.get(parse_package_id(pid)[3], 1), root.findtext(f".//{DC_DATE}") or "")
        if best is None or key > best[0]:
            best = (key, pid, rec, root)
    return best[1], best[2], best[3]


def write_csv(path: Path, label: str, header: list[str], rows: list[list]) -> None:
    # utf-8-sig so Excel shows dashes and quotes correctly; first line carries the label.
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        f.write(f"# {label}\n")
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def fmt_cats(cats: dict[str, list[str]]) -> str:
    return "; ".join(f"{c}: {', '.join(ws)}" for c, ws in cats.items())


_W: dict = {}  # per-worker state


def _init_worker(raw: str) -> None:
    rules = yaml.safe_load((ROOT / "config" / "demo_rules.yaml").read_text(encoding="utf-8"))
    ai_terms = compile_terms(load_terms(ROOT / "config" / "terms.yaml"))
    _W.update(rules=rules, ai_terms=ai_terms, raw=Path(raw), store=RawStore(Path(raw)),
              finder=MentionFinder(ai_terms, Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml"), rules))


def demo_bill(job: tuple) -> tuple[dict, list[dict]]:
    """Pick one bill's version, find and classify its AI mentions, and tier it."""
    (_, btype, number), versions = job
    rules, ai_terms = _W["rules"], _W["ai_terms"]
    pid, rec, root = pick_version(versions, _W["store"], _W["raw"], rules["version_rank"])
    provs = provisions(root)
    ms = _W["finder"].find(provs)
    title = min(versions, key=lambda x: stage_rank(x["package_id"]))["title"] or ""
    title_text = " ".join(filter(None, [title, bill_text.title(root), root.findtext(".//official-title")]))
    title_has_ai = any(True for t in ai_terms for _ in t.finditer(title_text))
    ai_provs = len({m["provision"] for m in ms})
    share = ai_provs / len(provs) if provs else 0.0
    classes = [m["classification"] for m in ms]
    bill = {
        "bill": f"{BILL_TYPES[btype][0]} {number}", "package_id": pid, "version": parse_package_id(pid)[3],
        "title": title, "title_has_ai": title_has_ai, "total_provisions": len(provs),
        "ai_provisions": ai_provs, "ai_share": share, "mentions": len(ms),
        "operative": classes.count("operative"),
        "competing": classes.count("competing_interpretations"),
        "directions": Counter(m["direction"] for m in ms if m["classification"] == "operative"),
        "tier": tier(classes, title_has_ai, share, rules["tiers"]["core_ai_share"]),
        "source_url": rec["source_url"],
    }
    for m in ms:
        m["bill"], m["package_id"], m["title"] = bill["bill"], pid, title
    return bill, ms


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="process only the first N bills (test runs)")
    parser.add_argument("--raw", type=Path, default=ROOT / "data" / "raw" / "bills")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "demo")
    parser.add_argument("--workers", type=int, default=default_workers(), help="processes (1 = serial)")
    args = parser.parse_args()

    rules = yaml.safe_load((ROOT / "config" / "demo_rules.yaml").read_text(encoding="utf-8"))
    label, tcfg = rules["label"], rules["tiers"]
    candidates = json.loads((ROOT / "data" / "processed" / "candidates.json").read_text(encoding="utf-8"))

    grouped: dict[tuple, list[dict]] = defaultdict(list)
    for p in candidates["packages"]:
        grouped[parse_package_id(p["package_id"])[:3]].append(p)
    keys = sorted(grouped, key=lambda k: (list(BILL_TYPES).index(k[1]), k[2]))[: args.limit]

    # One bill per task; results return in input order, so outputs match a serial run.
    results = pmap(demo_bill, [(key, grouped[key]) for key in keys], workers=args.workers,
                   initializer=_init_worker, initargs=(str(args.raw),))
    bills = [b for b, _ in results]
    mentions = [m for _, ms in results for m in ms]

    args.out.mkdir(parents=True, exist_ok=True)

    # mentions.csv
    write_csv(args.out / "mentions.csv", label,
              ["bill", "package_id", "section", "section_heading", "provision", "matched_terms", "classification",
               "readings", "evidence", "needs_review", "direction", "sentence_categories", "window_categories",
               "snippet", "label"],
              [[m["bill"], m["package_id"], m["section"], m["section_heading"], m["provision"],
                ", ".join(m["matched_terms"]), m["classification"], " | ".join(m["readings"]),
                " | ".join(f"{r}: {e}" for r, e in m["evidence"].items() if e), "yes" if m["review"] else "",
                m["direction"], fmt_cats(m["sentence_categories"]), fmt_cats(m["window_categories"]),
                m["snippet"], "PRELIMINARY"] for m in mentions])

    # bills.csv
    def bill_row(b):
        d = b["directions"]
        return [b["bill"], b["package_id"], b["version"], b["title"], b["tier"], b["total_provisions"],
                b["ai_provisions"], b["operative"], f"{b['ai_share']:.3f}", "yes" if b["title_has_ai"] else "",
                b["mentions"], b["competing"], d["restrictive"], d["enabling"], d["studies"], d["other"]]

    bill_header = ["bill", "package_id", "version", "title", "tier", "total_provisions", "ai_provisions",
                   "operative_ai_mentions", "ai_share", "ai_in_title", "ai_mentions", "competing_mentions",
                   "restrictive", "enabling", "studies", "other_direction"]
    write_csv(args.out / "bills.csv", label, bill_header + ["label"],
              [bill_row(b) + ["PRELIMINARY"] for b in bills])

    # top_ai_focused.csv: AI-focused bills ranked by operative mentions.
    focused = sorted(
        (b for b in bills if b["ai_share"] >= tcfg["focused_share"] or b["title_has_ai"]),
        key=lambda b: (-b["operative"], -b["ai_share"], b["bill"]),
    )[:15]
    write_csv(args.out / "top_ai_focused.csv", label, ["rank"] + bill_header + ["label"],
              [[i] + bill_row(b) + ["PRELIMINARY"] for i, b in enumerate(focused, 1)])

    # buried_ai.csv: long bills where AI is a small share, with their operative snippets.
    buried = sorted(
        (b for b in bills if b["total_provisions"] >= tcfg["buried_min_provisions"]
         and b["ai_share"] < tcfg["buried_max_share"] and b["operative"]),
        key=lambda b: (-b["operative"], b["bill"]),
    )[:10]
    by_bill = defaultdict(list)
    for m in mentions:
        by_bill[m["bill"]].append(m)
    write_csv(args.out / "buried_ai.csv", label,
              ["rank", "bill", "title", "total_provisions", "ai_share", "operative_ai_mentions", "section",
               "section_heading", "direction", "snippet", "label"],
              [[i, b["bill"], b["title"], b["total_provisions"], f"{b['ai_share']:.3f}", b["operative"],
                m["section"], m["section_heading"], m["direction"], m["snippet"], "PRELIMINARY"]
               for i, b in enumerate(buried, 1) for m in by_bill[b["bill"]] if m["classification"] == "operative"])

    # competing_interpretations.csv: the 10 clearest cases, rotating through conflict types so the
    # teammate sees variety, at most one per bill, and no near-duplicate text (companion bills).
    def conflict_type(m):
        r = m["readings"]
        if not m["same_sentence_conflict"]:
            return 5  # operative wording only in a nearby sentence: weakest
        if "list_mention" in r:
            return 1  # technology list inside an operative sentence
        if "non_binding" in r and m["nb_strong"]:
            return 2  # operative wording under a findings/sense-of signal
        if "definitional" in r and not m["evidence"]["definitional"].startswith("definitions provision"):
            return 3  # "means"/"has the meaning" right next to operative wording
        return 4  # incidental binding word inside a definitions provision, or "should" nearby

    pools = defaultdict(list)
    for m in mentions:
        if m["review"] and 150 <= len(m["snippet"]) <= 900:
            pools[conflict_type(m)].append(m)
    for p in pools.values():
        p.sort(key=lambda m: len(m["snippet"]))
    picked, seen_bills, seen_text = [], set(), set()
    while len(picked) < 10 and any(pools.values()):
        for t in sorted(pools):
            while pools[t]:
                m = pools[t].pop(0)
                text_key = " ".join(m["snippet"].split())[:200]
                if m["bill"] not in seen_bills and text_key not in seen_text:
                    picked.append(m)
                    seen_bills.add(m["bill"])
                    seen_text.add(text_key)
                    break
            if len(picked) == 10:
                break
    write_csv(args.out / "competing_interpretations.csv", label,
              ["case", "bill", "title", "section", "section_heading", "matched_terms", "reading_a", "evidence_a",
               "reading_b", "evidence_b", "other_readings", "snippet", "label"],
              [[i, m["bill"], m["title"], m["section"], m["section_heading"], ", ".join(m["matched_terms"]),
                m["readings"][0], m["evidence"].get(m["readings"][0], ""), m["readings"][1],
                m["evidence"].get(m["readings"][1], ""), " | ".join(m["readings"][2:]), m["snippet"], "PRELIMINARY"]
               for i, m in enumerate(picked, 1)])

    tier_counts = Counter(b["tier"] for b in bills)
    class_counts = Counter(m["classification"] for m in mentions)
    dir_counts = Counter(m["direction"] for m in mentions if m["classification"] == "operative")

    write_report(args.out / "demo_report.html", label, bills, mentions, tier_counts, class_counts, dir_counts,
                 focused, buried, by_bill)

    # Console summary
    print(f"\n*** {label} ***\n")
    print(f"Bills: {len(bills)}   AI mentions: {len(mentions)}\n")
    print(f"{'tier':<26} {'bills':>6}")
    for t in TIERS:
        print(f"{t:<26} {tier_counts[t]:>6}")
    print(f"\n{'mention classification':<26} {'mentions':>9} {'share':>7}")
    for c in CLASSES:
        print(f"{c:<26} {class_counts[c]:>9} {100 * class_counts[c] / max(len(mentions), 1):>6.1f}%")
    re_total = dir_counts["restrictive"] + dir_counts["enabling"]
    print(f"\nOperative mentions by direction ({class_counts['operative']} total):")
    for d in DIRECTIONS:
        print(f"  {d:<12} {dir_counts[d]:>6}")
    if re_total:
        print(f"Restrictive vs. enabling: {100 * dir_counts['restrictive'] / re_total:.1f}% / "
              f"{100 * dir_counts['enabling'] / re_total:.1f}%")
    print(f"\nSaved to {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}")
    return 0


# ---------------------------------------------------------------- HTML report

def _snip(s: str) -> str:
    return html.escape(s).replace("[[", "<mark>").replace("]]", "</mark>")


def _examples(tier_name, bills, by_bill, n=3):
    """Up to n readable snippets from different bills in a tier, preferring that tier's defining class."""
    want = {"core AI bill": "operative", "qualifying AI provision": "operative",
            "passing mention": None, "needs review": "competing_interpretations"}[tier_name]
    out = []
    for b in sorted((b for b in bills if b["tier"] == tier_name), key=lambda b: (-b["operative"], b["bill"])):
        cands = [m for m in by_bill[b["bill"]] if (want is None or m["classification"] == want)
                 and 150 <= len(m["snippet"]) <= 700]
        if cands:
            out.append((b, min(cands, key=lambda m: len(m["snippet"]))))
        if len(out) == n:
            break
    return out


def write_report(path, label, bills, mentions, tier_counts, class_counts, dir_counts, focused, buried, by_bill):
    re_total = dir_counts["restrictive"] + dir_counts["enabling"]
    r_pct = 100 * dir_counts["restrictive"] / re_total if re_total else 0

    tier_cards = "".join(
        f'<div class="card"><div class="num">{tier_counts[t]}</div><div class="cap">{html.escape(t)}</div></div>'
        for t in TIERS)
    class_rows = "".join(
        f"<tr><td>{c.replace('_', ' ')}</td><td class=r>{class_counts[c]}</td>"
        f"<td class=r>{100 * class_counts[c] / max(len(mentions), 1):.1f}%</td></tr>" for c in CLASSES)

    def bill_table(rows, extra_head, extra):
        head = "<tr><th>#</th><th>Bill</th><th>Title</th>" + extra_head + "</tr>"
        body = "".join(
            f"<tr><td class=r>{i}</td><td class=nowrap>{html.escape(b['bill'])}</td>"
            f"<td>{html.escape(b['title'])}</td>{extra(b)}</tr>" for i, b in enumerate(rows, 1))
        return f"<table>{head}{body}</table>"

    focused_tbl = bill_table(
        focused, "<th class=r>Operative AI mentions</th><th class=r>AI share</th><th>Tier</th>",
        lambda b: f"<td class=r>{b['operative']}</td><td class=r>{100 * b['ai_share']:.0f}%</td>"
                  f"<td>{html.escape(b['tier'])}</td>")
    buried_tbl = bill_table(
        buried, "<th class=r>Provisions</th><th class=r>AI share</th><th class=r>Operative AI mentions</th>",
        lambda b: f"<td class=r>{b['total_provisions']}</td><td class=r>{100 * b['ai_share']:.1f}%</td>"
                  f"<td class=r>{b['operative']}</td>")

    examples = ""
    for t in TIERS[:4]:
        items = "".join(
            f'<figure><figcaption><b>{html.escape(b["bill"])}</b> · {html.escape(m["section"])}'
            f'{" — " + html.escape(m["section_heading"]) if m["section_heading"] else ""}'
            f'<span class="tag">{html.escape(m["classification"].replace("_", " "))}'
            f'{" · " + m["direction"] if m["direction"] and m["classification"] == "operative" else ""}</span>'
            f'</figcaption><blockquote>{_snip(m["snippet"])}</blockquote>'
            + (f'<p class="readings">Readings: {html.escape(" vs. ".join(m["readings"]))}</p>' if m["review"] else "")
            + "</figure>"
            for b, m in _examples(t, bills, by_bill))
        examples += f"<h3>{html.escape(t)} <span class=count>({tier_counts[t]} bills)</span></h3>{items or '<p>No examples.</p>'}"

    # Page content only: the Artifact publisher wraps it in a document skeleton, and browsers
    # render it the same way when the file is opened locally.
    page = f"""<title>119th Congress AI Bills</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;600;700&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap">
<style>
/* Layout: one reading column for screen-sharing; summary first, then rankings, then verbatim bill text. */
:root {{
  --bg:#f7f8f6; --fg:#1b1f23; --muted:#58606a; --line:#d8ddd9; --card:#ffffff;
  --mark:#ffe28c; --warn-bg:#fff0d4; --warn-fg:#6b4500; --rest:#b4532a; --enab:#2f7d5b;
  --font-ui:"Public Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --font-law:"Source Serif 4", Georgia, "Times New Roman", serif;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg:#15181b; --fg:#e9ece9; --muted:#a3aaa6; --line:#2f353a; --card:#1d2125;
  --mark:#6e5500; --warn-bg:#3a2c0c; --warn-fg:#ffd98a; --rest:#e08a63; --enab:#6cc39b; color-scheme:dark; }} }}
:root[data-theme="dark"] {{
  --bg:#15181b; --fg:#e9ece9; --muted:#a3aaa6; --line:#2f353a; --card:#1d2125;
  --mark:#6e5500; --warn-bg:#3a2c0c; --warn-fg:#ffd98a; --rest:#e08a63; --enab:#6cc39b; color-scheme:dark; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--fg); font:17px/1.55 var(--font-ui); }}
main {{ max-width:1100px; margin:0 auto; padding-inline:16px; padding-block:24px 64px; }}
h1 {{ font-size:2rem; line-height:1.2; margin:.3em 0; text-wrap:balance; }}
h2 {{ margin-top:2.2em; border-bottom:2px solid var(--line); padding-bottom:.2em; text-wrap:balance; }}
h3 {{ text-wrap:balance; }}
.banner {{ background:var(--warn-bg); color:var(--warn-fg); padding:12px 16px; border-radius:8px; font-weight:600; }}
.sub {{ color:var(--muted); max-width:70ch; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }}
.num {{ font-size:2.2rem; font-weight:700; font-variant-numeric:tabular-nums; }} .cap {{ color:var(--muted); }}
.split {{ display:flex; height:28px; border-radius:6px; overflow:hidden; margin:10px 0; }}
.legend {{ display:flex; flex-wrap:wrap; gap:8px 24px; font-weight:600; font-variant-numeric:tabular-nums; }}
.legend span::before {{ content:""; display:inline-block; width:12px; height:12px; border-radius:3px;
  margin-right:8px; background:var(--swatch); vertical-align:-1px; }}
.wrap {{ overflow-x:auto; min-width:0; }}
table {{ border-collapse:collapse; width:100%; background:var(--card); font-size:.95rem; }}
th,td {{ border-bottom:1px solid var(--line); padding:8px 10px; text-align:left; vertical-align:top; }}
th {{ font-size:.8rem; color:var(--muted); text-transform:uppercase; letter-spacing:.04em; }}
.r {{ text-align:right; font-variant-numeric:tabular-nums; }} .nowrap {{ white-space:nowrap; }}
figure {{ margin:14px 0; background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 16px; }}
figcaption {{ color:var(--muted); }}
.tag {{ display:inline-block; margin-left:10px; font-size:.8rem; border:1px solid var(--line); border-radius:99px; padding:1px 9px; }}
blockquote {{ margin:8px 0 0; font-family:var(--font-law); font-size:1.05rem; overflow-wrap:anywhere; }}
mark {{ background:var(--mark); color:inherit; padding:0 2px; }}
.readings {{ margin:6px 0 0; color:var(--warn-fg); font-weight:600; }} .count {{ color:var(--muted); font-weight:400; }}
</style>
<main>
<p class="banner">{html.escape(label)}</p>
<h1>Which bills really legislate AI?</h1>
<p class="sub">119th Congress · {len(bills)} candidate bills · {len(mentions)} AI mentions, each classified from the text
around it with TORF-style legal-effect cues · generated {utc_now()[:10]}</p>

<h2>Preliminary tiers</h2><div class="cards">{tier_cards}</div>

<h2>Restrictive vs. enabling</h2>
<p>Across {class_counts['operative']} operative AI mentions ({dir_counts['studies']} studies and {dir_counts['other']} other not shown):</p>
<div class="split" role="img" aria-label="Restrictive {r_pct:.0f} percent, enabling {100 - r_pct:.0f} percent">
<div style="width:{r_pct:.1f}%;background:var(--rest)"></div><div style="width:{100 - r_pct:.1f}%;background:var(--enab)"></div>
</div>
<div class="legend"><span style="--swatch:var(--rest)">Restrictive {dir_counts['restrictive']} · {r_pct:.0f}%</span>
<span style="--swatch:var(--enab)">Enabling {dir_counts['enabling']} · {100 - r_pct:.0f}%</span></div>

<h2>How mentions were classified</h2>
<div class="wrap"><table><tr><th>Classification</th><th class=r>Mentions</th><th class=r>Share</th></tr>{class_rows}</table></div>

<h2>Top AI-focused bills</h2>
<p class="sub">AI share ≥ 20% of provisions or an AI term in the title, ranked by operative AI mentions.</p>
<div class="wrap">{focused_tbl}</div>

<h2>AI buried in big bills</h2>
<p class="sub">200+ provisions with AI in under 5% of them, ranked by operative AI mentions.</p>
<div class="wrap">{buried_tbl}</div>

<h2>Examples by tier</h2>
<p class="sub">AI terms highlighted. Text is verbatim from the bill.</p>
{examples}
<p class="banner" style="margin-top:2em">{html.escape(label)}</p>
</main>
"""
    path.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
