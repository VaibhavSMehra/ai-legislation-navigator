"""Build widened AI units: the sections of relevant bills to classify. PRELIMINARY, RULE-BASED.

Scope is the frozen set of 499 bills tiered "core AI bill" or "qualifying AI provision" by
the demo (data/processed/units/bill_set.csv, written on first run from demo/bills.csv).
A unit is one section. Rules are applied cumulatively, and each unit records the first
step that included it:

  0  base        operative or competing mention under the demo rules
  1  headings    ...minus definitions, findings, sense-of, purpose, short-title sections
  2  name_only   ...minus mentions whose AI terms only appear inside a proper name
  3  amendatory  + "is amended", "by inserting", ... count as operative
  4  lead_in     + numbered items inherit their lead-in's operative wording
  5  other       + sections whose remaining mentions are "other" (short titles skipped)
  6  defined     + sections using a term the bill defines with an AI term
  7  core_op     + every operative section of a core AI bill (no AI term needed)
  8  ghost_ai    + sections with no AI term that describe what AI does (Ghost AI language model,
                 navigator-models/; navigator.tagging.ghost_ai). High confidence only; Low
                 confidence goes to ghost_review.jsonl for a reviewer

Also checks the other candidate bills under the final rules and reports how many would
join the relevant set (they are not added; the bill set stays fixed).

Outputs in data/processed/units/:
  units.jsonl            one unit per line: text, rule, mentions, AI term offsets, defined terms
  defined_terms.jsonl    defined terms per bill
  excluded_sections.jsonl  sections with AI terms that are not units, with the reason
  unit_counts.json       counts per step
  extra_bills.csv        candidate bills outside the set that the final rules would qualify
  ghost_review.jsonl     low-confidence ghost AI sections, with the matched wording and the reason

Usage:
    python scripts/build_units.py [--limit N] [--workers N]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_demo import pick_version  # noqa: E402
from export_share_index import read_csv  # noqa: E402
from export_candidates import BILL_TYPES, parse_package_id  # noqa: E402
from fetch_candidates import load_terms, utc_now  # noqa: E402
from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse import definitions as defs  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.keywords import compile_pattern, compile_terms  # noqa: E402
from navigator.parse.provisions import provisions  # noqa: E402
from navigator.sources.bulk import RawStore  # noqa: E402
from navigator.tagging.ghost_ai import GhostMatcher  # noqa: E402
from navigator.tagging.legal_effect import Lexicon  # noqa: E402
from navigator.tagging.mentions import MentionFinder, _categories, group_sections, tier  # noqa: E402

UNITS = ROOT / "data" / "processed" / "units"
STEPS = ["base", "headings", "name_only", "amendatory", "lead_in", "other", "defined", "core_op", "ghost_ai"]
OP = {"operative", "competing_interpretations"}
RELEVANT = {"core AI bill", "qualifying AI provision"}

_W: dict = {}  # per-worker state


def _init_worker() -> None:
    demo = yaml.safe_load((ROOT / "config" / "demo_rules.yaml").read_text(encoding="utf-8"))
    unit = yaml.safe_load((ROOT / "config" / "unit_rules.yaml").read_text(encoding="utf-8"))
    lex = Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml")
    ai = compile_terms(load_terms(ROOT / "config" / "terms.yaml"))
    step = lambda **o: MentionFinder(ai, lex, {**demo, **o})  # noqa: E731
    _W.update(
        demo=demo, unit=unit, lex=lex, ai=ai,
        f_base=step(),
        f_name=step(name_words=unit["name_words"]),
        f_amend=step(name_words=unit["name_words"], binding_categories=unit["binding_categories"]),
        f_final=step(name_words=unit["name_words"], binding_categories=unit["binding_categories"],
                     lead_in_carry=True),
        exclude=re.compile("|".join(compile_pattern(p) for p in unit["exclude_section_headings"]), re.IGNORECASE),
        binding=tuple(unit["binding_categories"]),
        store=RawStore(ROOT / "data" / "raw" / "bills"),
        ghost=GhostMatcher.from_model(),
    )


def _units_from(mentions: list[dict], classes: set[str]) -> set[int]:
    return {m["section_index"] for m in mentions if m["classification"] in classes}


def process_bill(job: dict) -> dict:
    """Unit steps, units, defined terms, and exclusions for one bill."""
    w = _W
    if job.get("package_id"):
        rec = w["store"].records[job["package_id"]]
        root = bill_text.parse((ROOT / "data" / "raw" / "bills" / rec["path"]).read_bytes())
        pid = job["package_id"]
    else:  # bills outside the frozen set: choose the version the demo rules would
        pid, rec, root = pick_version(job["versions"], w["store"], ROOT / "data" / "raw" / "bills",
                                      w["demo"]["version_rank"])
    provs = provisions(root)
    sections = group_sections(provs)
    excluded_heading = {k for k, s in enumerate(sections) if w["exclude"].search(s.heading)}

    m_base = w["f_base"].find(provs)
    m_name = w["f_name"].find(provs)
    m_amend = w["f_amend"].find(provs)
    m_final = w["f_final"].find(provs)
    defined = defs.extract(provs, w["ai"], w["unit"]["defined_terms"], tech=w["f_final"].tech,
                           is_name_only=w["f_final"].is_name_only)
    m_defined = w["f_final"].find(provs, defs.propagation_terms(defined, w["ai"]))

    # Excluded headings (definitions, findings, sense of, purposes, short title) apply from step 1 on:
    # those sections are context, not provisions to classify.
    base = _units_from(m_base, OP)
    steps = [base, base - excluded_heading, _units_from(m_name, OP) - excluded_heading,
             _units_from(m_amend, OP) - excluded_heading, _units_from(m_final, OP) - excluded_heading]
    steps.append(steps[-1] | (_units_from(m_final, {"other"}) - excluded_heading))
    steps.append(steps[-1] | (_units_from(m_defined, OP | {"other"}) - excluded_heading))
    core_op = set()
    if job.get("tier") == "core AI bill":
        for k, s in enumerate(sections):
            if k in excluded_heading or re.search("table of contents", s.heading, re.I):
                continue
            if any(c in _categories(w["lex"], s.text) for c in w["binding"]):
                core_op.add(k)
    steps.append(steps[-1] | core_op)

    # Ghost AI language: sections that never name AI (neither our terms, the model's vocabulary, nor
    # a term the bill defines with an AI term) but describe an AI function. The model is matched per
    # provision, as it was built: across a whole section, a cue ("software") and a pattern
    # ("autonomous") co-occur by chance. A section qualifies through its best provision.
    ghost, ghost_review = {}, []
    ai_defined = defs.propagation_terms(defined, w["ai"])
    rank = {"identified": 2, "review": 1}
    for k, s in enumerate(sections):
        if k in steps[-1] or k in excluded_heading or re.search("table of contents", s.heading, re.I):
            continue
        if w["f_final"].ai_matches(s.text) or w["f_final"].ai_matches(s.text, terms=ai_defined)                 or w["ghost"].names_ai(s.text):
            continue  # names AI: the keyword route already decided this section
        best = None
        for start, _end, prov in s.provisions:
            r = w["ghost"].match(prov.body_text)
            if r.category in rank and (best is None or rank[r.category] > rank[best[1].category]):
                best = (start, r, prov.label)
        if best is None:
            continue
        start, r, label = best
        found = {**r.as_dict(), "provision": label,
                 "references": [{**x, "span": [x["span"][0] + start, x["span"][1] + start]}
                                for x in r.as_dict()["references"]]}
        if r.category == "identified":
            ghost[k] = found
        else:
            ghost_review.append({"bill": job["bill"], "package_id": pid, "section": s.label, "section_index": k,
                                 "heading": s.heading, **found, "snippet": _ghost_snippet(s.text, found)})
    steps.append(steps[-1] | set(ghost))
    final = steps[-1]

    # Classes under the final rules (keyword + defined terms), for tiering bills outside the set.
    classes = [m["classification"] for m in m_defined if m["classification"] != "name_only"]
    title = job.get("title") or bill_text.title(root) or ""
    title_has_ai = any(True for t in w["ai"] for _ in t.finditer(title))
    ai_secs = {m["section_index"] for m in m_defined if m["classification"] != "name_only"}
    final_tier = tier(classes, title_has_ai, len(ai_secs) / max(len(provs), 1), w["demo"]["tiers"]["core_ai_share"])

    first_step = {}
    for k, st in enumerate(steps):
        for idx in st:
            first_step.setdefault(idx, STEPS[k])

    by_section: dict[int, list[dict]] = {}
    for m in m_defined:
        by_section.setdefault(m["section_index"], []).append(m)

    units = []
    for idx, s in enumerate(sections):
        if idx not in final:
            continue
        ms = [m for m in by_section.get(idx, []) if m["classification"] != "name_only"]
        used = defs.terms_used(s.text, defined)
        g = ghost.get(idx)
        units.append({
            "unit_id": hashlib.sha1(f"{pid}|{idx}|{s.label}".encode()).hexdigest()[:12],
            "bill": job["bill"], "package_id": pid, "section": s.label, "section_index": idx,
            "heading": s.heading, "rule": first_step[idx], "chars": len(s.text),
            "text_sha256": hashlib.sha256(s.text.encode()).hexdigest(),
            "mention_classes": dict(Counter(m["classification"] for m in ms)),
            "directions": dict(Counter(m["direction"] for m in ms if m["classification"] == "operative")),
            "ai_terms": sorted({t for m in ms for t in m["matched_terms"]}),
            # Ghost units have no AI term; their matched wording stands in so trimming centers on it.
            "ai_spans": [[a, b, t] for m in ms for a, b, t in m["spans"]] if not g else
                        [[*ref["span"], f"ghost:{ref['function']}"] for ref in g["references"]],
            "defined_terms_used": [{"term": d.name, "defined_in": d.provision, "ai_defined": d.ai_defined}
                                   for d in used],
            **({"ghost_ai": g} if g else {}),
            "text": s.text,
        })

    excluded = []
    for idx, ms in by_section.items():
        if idx in final:
            continue
        cls = Counter(m["classification"] for m in ms)
        if idx in excluded_heading:  # e.g. "heading: definitions", "heading: short title"
            reason = "heading: " + w["exclude"].search(sections[idx].heading).group(0).lower()
        elif set(cls) == {"name_only"}:
            reason = "name_only"
        else:
            reason = cls.most_common(1)[0][0]
        excluded.append({"bill": job["bill"], "package_id": pid, "section": sections[idx].label,
                         "section_index": idx, "heading": sections[idx].heading, "reason": reason,
                         "classes": dict(cls), "ai_terms": sorted({t for m in ms for t in m["matched_terms"]}),
                         "snippet": ms[0]["snippet"][:500]})
    for idx, s in enumerate(sections):  # the finder skips tables of contents; record them here
        if re.search("table of contents", s.heading, re.I) and w["f_base"].ai_matches(s.text):
            excluded.append({"bill": job["bill"], "package_id": pid, "section": s.label,
                             "section_index": idx, "heading": s.heading,
                             "reason": "table_of_contents", "classes": {}, "ai_terms": [], "snippet": ""})

    return {
        "bill": job["bill"], "package_id": pid, "in_set": job.get("in_set", False), "final_tier": final_tier,
        "step_counts": [len(st) for st in steps],
        "units": units, "excluded": excluded, "ghost_review": ghost_review,
        "defined_terms": [{"bill": job["bill"], "package_id": pid, "term": d.name, "defined_in": d.provision,
                           "ai_defined": d.ai_defined, "ai_terms_in_definition": list(d.ai_terms)} for d in defined],
    }


def _ghost_snippet(text: str, found: dict, side: int = 200) -> str:
    a, b = found["references"][0]["span"]
    return ("..." if a > side else "") + text[max(0, a - side):b + side] + ("..." if b + side < len(text) else "")


def freeze_bill_set() -> list[dict]:
    path = UNITS / "bill_set.csv"
    if not path.exists():
        UNITS.mkdir(parents=True, exist_ok=True)
        rows = [b for b in read_csv(ROOT / "data" / "processed" / "demo" / "bills.csv") if b["tier"] in RELEVANT]
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ["bill", "package_id", "title", "tier", "total_provisions", "ai_share"])
            w.writeheader()
            w.writerows({k: r[k] for k in w.fieldnames} for r in rows)
        print(f"Froze {len(rows)} bills to {path.relative_to(ROOT)}")
    return list(csv.DictReader(path.open(encoding="utf-8")))


def write_jsonl(path: Path, rows) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="only the first N bills of the set (test runs)")
    parser.add_argument("--workers", type=int, default=default_workers(), help="processes (1 = serial)")
    parser.add_argument("--out", type=Path, default=UNITS)
    args = parser.parse_args()

    bill_set = freeze_bill_set()
    in_set = {b["bill"] for b in bill_set}
    jobs = [{"bill": b["bill"], "package_id": b["package_id"], "title": b["title"], "tier": b["tier"], "in_set": True}
            for b in bill_set][: args.limit]

    # Candidate bills outside the set, for the "would also qualify" check.
    if args.limit is None:
        versions: dict[str, list[dict]] = {}
        for p in json.loads((ROOT / "data" / "processed" / "candidates.json").read_text(encoding="utf-8"))["packages"]:
            _, bt, num, _ = parse_package_id(p["package_id"])
            label = f"{BILL_TYPES[bt][0]} {num}"
            if label not in in_set:
                versions.setdefault(label, []).append(p)
        jobs += [{"bill": b, "versions": v} for b, v in sorted(versions.items())]

    t0 = time.perf_counter()
    results = pmap(process_bill, jobs, workers=args.workers, initializer=_init_worker)
    elapsed = time.perf_counter() - t0

    inside = [r for r in results if r["in_set"]]
    outside = [r for r in results if not r["in_set"]]
    args.out.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.out / "units.jsonl", (u for r in inside for u in r["units"]))
    write_jsonl(args.out / "defined_terms.jsonl", (d for r in inside for d in r["defined_terms"]))
    write_jsonl(args.out / "excluded_sections.jsonl", (e for r in inside for e in r["excluded"]))
    write_jsonl(args.out / "ghost_review.jsonl", (e for r in inside for e in r["ghost_review"]))
    counts = [sum(r["step_counts"][k] for r in inside) for k in range(len(STEPS))]
    extra = [r for r in outside if r["final_tier"] in RELEVANT]
    with (args.out / "extra_bills.csv").open("w", encoding="utf-8", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["bill", "package_id", "tier_under_unit_rules"])
        wr.writerows([r["bill"], r["package_id"], r["final_tier"]] for r in extra)
    units = [u for r in inside for u in r["units"]]
    summary = {
        "generated_at": utc_now(), "bills": len(inside), "workers": args.workers, "seconds": round(elapsed, 1),
        "steps": dict(zip(STEPS, counts)),
        "units_by_rule": dict(Counter(u["rule"] for u in units)),
        "excluded_by_reason": dict(Counter(e["reason"] for r in inside for e in r["excluded"])),
        "defined_terms": sum(len(r["defined_terms"]) for r in inside),
        "ai_defined_terms": sum(d["ai_defined"] for r in inside for d in r["defined_terms"]),
        "outside_bills_checked": len(outside), "outside_bills_that_would_qualify": len(extra),
        "ghost_ai": {"identified_units": sum(u["rule"] == "ghost_ai" for u in units),
                     "for_review": sum(len(r["ghost_review"]) for r in inside),
                     "functions": dict(Counter(f for u in units if "ghost_ai" in u for f in u["ghost_ai"]["functions"])),
                     "outside_bills_with_identified_sections": sum(r["step_counts"][-1] > r["step_counts"][-2]
                                                                   for r in outside)},
    }
    (args.out / "unit_counts.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print(f"\n*** PRELIMINARY, RULE-BASED ***  {len(inside)} bills, {elapsed:.1f}s with {args.workers} workers\n")
    print(f"{'step':<12} {'units (cumulative)':>19}")
    for name, c in zip(STEPS, counts):
        print(f"{name:<12} {c:>19}")
    print(f"\nUnits by first rule: {summary['units_by_rule']}")
    print(f"Excluded AI sections by reason: {summary['excluded_by_reason']}")
    print(f"Defined terms: {summary['defined_terms']} ({summary['ai_defined_terms']} AI-defined)")
    gh = summary["ghost_ai"]
    print(f"Ghost AI language: {gh['identified_units']} units identified, {gh['for_review']} sections for review; "
          f"functions {gh['functions']}")
    if outside:
        print(f"Other candidate bills checked: {len(outside)}; would qualify under unit rules: {len(extra)} "
              f"({dict(Counter(r['final_tier'] for r in extra))})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
