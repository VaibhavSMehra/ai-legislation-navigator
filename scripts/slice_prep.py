"""Data prep for the vertical-slice demo (federal only, no external model calls).

Subcommands:
  find-arbitration   bills among the AI candidates that amend Title 9 (FAA) or address
                     arbitration / mediation / dispute resolution; writes
                     data/processed/slice/arbitration_hits.json and prints a report
  export-bills       data/bills/<bill>.json for up to N bills with accepted labels in the
                     given clusters, always including the arbitration bills
  codebook           data/codebook.txt from config/taxonomy.yaml (CONFIDENTIAL, gitignored)
  vocabulary         data/vocabulary.md from the team's AI Search Vocabulary document,
                     cross-referenced with config/terms.yaml

Usage:
    python scripts/slice_prep.py find-arbitration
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

import build_units  # noqa: E402
from export_share_index import read_csv  # noqa: E402
from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.provisions import provisions  # noqa: E402
from navigator.slice import arbitration as arb  # noqa: E402
from navigator.slice import ids  # noqa: E402
from navigator.tagging.mentions import group_sections  # noqa: E402

SLICE = ROOT / "data" / "processed" / "slice"
RUNS = {  # classification runs whose accepted labels count as "current labels" (latest first)
    "p4 sample45": ROOT / "data" / "processed" / "taxonomy_sample45",
    "p3 sample": ROOT / "data" / "processed" / "taxonomy",
}


def scan_bill(job: dict) -> list[dict]:
    """Sections of one bill's classification version with Title 9 or ADR language."""
    w = build_units._W
    rec = w["store"].records[job["package_id"]]
    root = bill_text.parse((ROOT / "data" / "raw" / "bills" / rec["path"]).read_bytes())
    provs = provisions(root)
    out = []
    for idx, sec in enumerate(group_sections(provs)):
        hit = arb.find(sec.text)
        if not hit["title9"] and not hit["adr"]:
            continue
        ai = [(s, e) for s, e, t in w["f_final"].ai_matches(sec.text)
              if not w["f_final"].is_name_only(sec.text, s, e)]
        out.append({**job, "section_index": idx, "section": sec.label, "heading": sec.heading,
                    "chars": len(sec.text), **hit,
                    "ai_terms": sorted({t for s, e, t in w["f_final"].ai_matches(sec.text)}),
                    "ai_in_section": bool(ai),
                    "same_sentence": arb.sentence_cooccurs(sec.text, sec.sentences, ai)[:3]})
    return out


def current_labels() -> dict[tuple[str, int], list[dict]]:
    """(package_id, section_index) -> accepted labels from the latest run that classified it."""
    out: dict[tuple[str, int], list[dict]] = {}
    for run, path in RUNS.items():
        if not (path / "labels.jsonl").exists():
            continue
        seen = defaultdict(list)
        for line in (path / "labels.jsonl").open(encoding="utf-8"):
            lab = json.loads(line)
            if lab["status"] == "accepted":
                seen[(lab["package_id"], lab["section_index"])].append({"run": run, "code": lab["code"],
                                                                         "confidence": lab["confidence"]})
        for key, labs in seen.items():
            out.setdefault(key, labs)  # earlier (newer) run wins
    return out


def cmd_find_arbitration(args) -> int:
    demo = read_csv(ROOT / "data" / "processed" / "demo" / "bills.csv")
    jobs = [{"bill": b["bill"], "package_id": b["package_id"], "title": b["title"], "tier": b["tier"]} for b in demo]
    hits = [h for hs in pmap(scan_bill, jobs, workers=args.workers, initializer=build_units._init_worker) for h in hs]
    units = {(json.loads(l)["package_id"], json.loads(l)["section_index"]): json.loads(l)["rule"]
             for l in (build_units.UNITS / "units.jsonl").open(encoding="utf-8")}
    labels = current_labels()
    for h in hits:
        h["unit_rule"] = units.get((h["package_id"], h["section_index"]), "")
        h["labels"] = labels.get((h["package_id"], h["section_index"]), [])
    SLICE.mkdir(parents=True, exist_ok=True)
    (SLICE / "arbitration_hits.json").write_text(json.dumps(hits, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    by_bill = defaultdict(list)
    for h in hits:
        by_bill[h["bill"]].append(h)
    title9 = {b for b, hs in by_bill.items() if any(h["title9"] for h in hs)}
    ai_adr = {b for b, hs in by_bill.items() if any(h["ai_in_section"] and h["adr"] for h in hs)}
    print(f"Scanned {len(jobs)} candidate bills: {len(by_bill)} have Title 9 or ADR language "
          f"({len(hits)} sections). Title 9 / FAA references: {len(title9)} bills. "
          f"ADR + AI in the same section: {len(ai_adr)} bills.\n")
    for b in sorted(by_bill, key=lambda b: (b not in title9, b not in ai_adr, b)):
        hs = by_bill[b]
        tag = ("TITLE 9 " if b in title9 else "") + ("AI+ADR" if b in ai_adr else "")
        print(f"{b} [{hs[0]['tier']}] {hs[0]['title'][:70]}  {tag}")
        for h in hs:
            if not (h["title9"] or (h["ai_in_section"] and h["adr"])):
                continue
            labs = ", ".join(f"{l['code']}({l['confidence'][0]})" for l in h["labels"]) or "not classified"
            print(f"   {h['section']:<22} [{h['heading'][:45]}] adr={h['adr']} t9={len(h['title9'])} "
                  f"ai={h['ai_terms']} unit={h['unit_rule'] or '-'} labels={labs}")
            for s in h["same_sentence"][:1]:
                print(f"      \"{s[:220]}\"")
    print(f"\nADR words only, no AI term in the section: {len(set(by_bill) - title9 - ai_adr)} bills")
    return 0


def cmd_export_bills(args) -> int:
    """data/bills/<bill>.json for every classified bill, or (with export.clusters / max_bills set)
    up to N bills ranked by accepted labels in those clusters. Arbitration bills always come first."""
    import pickle

    import yaml

    from export_share_index import links
    from navigator.slice import export as ex

    cfg = yaml.safe_load((ROOT / "config" / "slice.yaml").read_text(encoding="utf-8"))
    ecfg = cfg["export"]
    arb_bills = {b: (group, note) for group, bills in cfg["arbitration_bills"].items() for b, note in bills.items()}
    labels = ex.load_labels([ROOT / p for p in ecfg["runs"]])
    units_by_bill = defaultdict(list)
    for line in (build_units.UNITS / "units.jsonl").open(encoding="utf-8"):
        u = json.loads(line)
        units_by_bill[u["bill"]].append(u)

    # Accepted labels in the clusters of interest, per bill (every cluster when none are configured).
    clusters = ecfg.get("clusters") or []
    counts = defaultdict(Counter)
    classified = {bill for bill, units in units_by_bill.items() if any(u["unit_id"] in labels for u in units)}
    for bill, units in units_by_bill.items():
        for u in units:
            for lab in labels.get(u["unit_id"]) or []:
                if lab["status"] == "accepted" and (not clusters or lab["cluster"] in clusters):
                    counts[bill][lab["cluster"]] += 1
    pool = (classified if not clusters else set(counts)) - set(arb_bills)
    others = sorted(pool, key=lambda b: (*(-counts[b][c] for c in clusters), -sum(counts[b].values()), b))
    cap = ecfg.get("max_bills")
    chosen = list(arb_bills) + (others if cap is None else others[: max(0, cap - len(arb_bills))])

    g = pickle.loads((ROOT / "data" / "processed" / "graph" / "graph.pkl").read_bytes())["graph"]
    by_label = {d["label"]: n for n, d in g.nodes(data=True) if d["type"] == "Bill"}
    bill_set = {r["bill"]: r for r in csv.DictReader((build_units.UNITS / "bill_set.csv").open(encoding="utf-8"))}
    build_units._init_worker()
    out_dir = ROOT / "data" / "bills"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.json"):
        old.unlink()
    summary = []
    for bill in chosen:
        nid = by_label[bill]
        d = g.nodes[nid]
        pid = bill_set[bill]["package_id"]
        html_url, pdf_url, congress_url = links(pid)
        edges = list(g.out_edges(nid, data=True))
        jur = "US-federal"  # the only jurisdiction this exporter produces; others come from their own adapters
        prefix = cfg["jurisdictions"][jur]["id_prefix"]
        version = pid.rsplit(str(d["number"]), 1)[1]
        bid = ids.bill_id(prefix, 119, d["type_code"], d["number"])
        manifest_path = build_units._W["store"].records[pid]["path"]  # "<session>/<type>/<file>"
        meta = {
            "id": bid, "jurisdiction": jur, "session": "119", "congress_session": int(manifest_path.split("/")[0]),
            "chamber": d["origin_chamber"], "bill_type": d["type_code"], "bill_type_label": d["bill_type"],
            "number": d["number"], "version": version, "version_id": ids.version_id(bid, version),
            "bill": bill, "title": d["title"], "tier": d["tier"], "package_id": pid,
            "introduced_date": d["introduced_date"], "origin_chamber": d["origin_chamber"],
            "policy_area": d["policy_area"],
            "latest_action": {"date": d["latest_action_date"], "text": d["latest_action"]},
            "sponsors": [g.nodes[v]["name"] for _, v, e in edges if e["type"] == "sponsoredBy" and e["role"] == "sponsor"],
            "cosponsor_count": sum(1 for _, v, e in edges if e["type"] == "sponsoredBy" and e["role"] == "cosponsor"),
            "committees": [g.nodes[v]["name"] for _, v, e in edges if e["type"] == "referredTo"],
            "companions": sorted({g.nodes[v]["label"] for _, v, e in edges if e["type"] == "companionOf"}
                                 | {g.nodes[u]["label"] for u, _, e in g.in_edges(nid, data=True) if e["type"] == "companionOf"}),
            "urls": {"govinfo_html": html_url, "govinfo_pdf": pdf_url, "congress_gov": congress_url,
                     "billstatus": d["billstatus_source"]},
            "arbitration": {"group": arb_bills[bill][0], "note": arb_bills[bill][1]} if bill in arb_bills else None,
        }
        rec = ex.bill_record(meta, units_by_bill[bill], labels, build_units._W, ROOT / "data" / "raw" / "bills")
        (out_dir / f"{bill.replace('.', '').replace(' ', '_')}.json").write_text(
            json.dumps(rec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        secs = rec["sections"]
        summary.append((bill, bill in arb_bills, len(secs), sum(s["classified"] for s in secs),
                        sum(1 for s in secs for l in s["labels"] if l["status"] == "accepted"),
                        sum(s["on_boundary"] for s in secs), counts[bill]["H"], counts[bill]["A"]))
    summary.sort(key=lambda r: (not r[1], r[0]))
    print(f"{len(chosen)} bills -> {out_dir.relative_to(ROOT)} (gitignored)")
    print(f"{'bill':<11} {'arb':<4} {'sections':>8} {'classified':>10} {'accepted':>8} {'onBoundary':>10} {'H':>3} {'A':>3}")
    for row in summary:
        print(f"{row[0]:<11} {'yes' if row[1] else '':<4} {row[2]:>8} {row[3]:>10} {row[4]:>8} {row[5]:>10} {row[6]:>3} {row[7]:>3}")
    return 0


def cmd_codebook(args) -> int:
    """data/codebook.txt: the taxonomy as plain text for prompts and the SKOS build. CONFIDENTIAL."""
    import yaml
    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    lines = [f"# CONFIDENTIAL: AAA AI Legislation Taxonomy, version {tax['version']}. Generated from "
             "config/taxonomy.yaml. Gitignored: never commit or share.", ""]
    for c in tax["clusters"]:
        lines += [f"CLUSTER {c['code']} | {c['title']}", f"  {c['description']}", ""]
        for t in [t for t in tax["topics"] if t["cluster"] == c["code"]]:
            lines += [f"TOPIC {t['code']} | {t['title']}", f"  Definition: {t['definition']}",
                      f"  Includes: {t['includes']}", f"  Boundary: {t['boundary']}", ""]
        o = next(o for o in tax["other_codes"] if o["cluster"] == c["code"])
        lines += [f"OTHER {o['code']} | {o['title']}", f"  {o['definition']} {o['boundary']}", ""]
    for w in tax["watchlist"]:
        lines += [f"WATCHLIST {w['code']} | {w['title']}", f"  Definition: {w['definition']}",
                  f"  Boundary: {w['boundary']}", f"  Promotion trigger: {w['promotion_trigger']}",
                  f"  Related: {', '.join(w['related'])}", ""]
    out = ROOT / "data" / "codebook.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(tax['clusters'])} clusters, {len(tax['topics'])} topics, {len(tax['other_codes'])} other codes, "
          f"{len(tax['watchlist'])} watchlist -> {out.relative_to(ROOT)} (gitignored)")
    return 0


def cmd_vocabulary(args) -> int:
    """data/vocabulary.md from the team's vocabulary document, unless it already exists."""
    from navigator.parse.keywords import compile_terms
    from navigator.slice import vocabulary as voc
    from fetch_candidates import load_terms
    out = ROOT / "data" / "vocabulary.md"
    if out.exists() and not args.force:
        print(f"{out.relative_to(ROOT)} exists; pass --force to regenerate")
        return 0
    doc = voc.parse_docx(args.docx)
    terms = compile_terms(load_terms(ROOT / "config" / "terms.yaml"))
    coverage = lambda v: [t.term for t in terms if any(True for _ in t.finditer(v))]  # noqa: E731
    out.write_text(voc.render_markdown(doc, coverage) + "\n", encoding="utf-8")
    cs = voc.concepts(doc)
    covered = [c for c in cs if c["section"] <= 7 and any(coverage(v) for v in c["variants"])]
    ai_terms = [c for c in cs if c["section"] <= 7]
    print(f"{len(cs)} concepts ({len(ai_terms)} AI-identifying, {len(cs) - len(ai_terms)} governance), "
          f"signals {dict(sorted(Counter(c['signal'] for c in cs).items()))}; "
          f"{len(covered)}/{len(ai_terms)} AI concepts already matched by config/terms.yaml -> {out.relative_to(ROOT)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("find-arbitration")
    p.add_argument("--workers", type=int, default=default_workers())
    sub.add_parser("export-bills")
    sub.add_parser("codebook")
    p = sub.add_parser("vocabulary")
    p.add_argument("--docx", type=Path, default=Path.home() / "Downloads" /
                   "AI Legislation Navigator - AI Search Vocabulary V3.3.1.docx")
    p.add_argument("--force", action="store_true")
    args = parser.parse_args()
    return {"find-arbitration": cmd_find_arbitration, "export-bills": cmd_export_bills, "codebook": cmd_codebook,
            "vocabulary": cmd_vocabulary}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
