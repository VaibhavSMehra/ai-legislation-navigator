"""Export 10 example sections for Don's prototype: data/processed/share/demo_sections.json.

Picks sections by fixed rules (seeded, readable length, at most one per bill):
  2 restrictive, 2 enabling, 1 study (operative AI mentions with that direction)
  1 definitional (a definitions section that defines an AI term)
  1 non-binding (findings or sense-of-Congress text about AI)
  2 competing interpretations (H.Res. 1471 plus one same-sentence conflict elsewhere)
  1 NDAA section where AI is buried in a very large bill

Each section carries its full text (public domain), sentence spans with legal-effect cues,
AI term offsets, the defined terms it uses, and GovInfo/Congress.gov links. Offsets are
character positions in `text`. No taxonomy content. Labels are preliminary and rule-based.

Usage:
    python scripts/export_demo_sections.py
"""

from __future__ import annotations

import csv
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import build_units  # noqa: E402
from export_share_index import links, read_csv  # noqa: E402
from fetch_candidates import utc_now  # noqa: E402
from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse import definitions as defs  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.provisions import provisions  # noqa: E402
from navigator.tagging.mentions import group_sections  # noqa: E402

OUT = ROOT / "data" / "processed" / "share" / "demo_sections.json"
LABEL = "PRELIMINARY, RULE-BASED, UNCALIBRATED: keyword rules, not legal analysis; not validated."
NDAA = {"S. 1071", "S. 2296", "H.R. 8800", "S. 4784"}
REQUIRED_COMPETING = "H.Res. 1471"
MIN_CHARS, MAX_CHARS = 500, 4000
SEED = 119


def _bill_parts(job: dict):
    """Parse one bill and run the final unit rules: sections, mentions, defined terms."""
    w = build_units._W
    rec = w["store"].records[job["package_id"]]
    root = bill_text.parse((ROOT / "data" / "raw" / "bills" / rec["path"]).read_bytes())
    provs = provisions(root)
    defined = defs.extract(provs, w["ai"], w["unit"]["defined_terms"], tech=w["f_final"].tech,
                           is_name_only=w["f_final"].is_name_only)
    extra = defs.propagation_terms(defined, w["ai"])
    mentions = w["f_final"].find(provs, extra)
    return provs, group_sections(provs), defined, extra, mentions


def summarize_bill(job: dict) -> list[dict]:
    """One summary per section with AI mentions, for selection."""
    provs, sections, defined, _, mentions = _bill_parts(job)
    by_sec: dict[int, list[dict]] = {}
    for m in mentions:
        by_sec.setdefault(m["section_index"], []).append(m)
    out = []
    for idx, ms in by_sec.items():
        sec = sections[idx]
        ops = [m for m in ms if m["classification"] == "operative"]
        out.append({
            **job, "section_index": idx, "section": sec.label, "heading": sec.heading, "chars": len(sec.text),
            "classes": dict(Counter(m["classification"] for m in ms)),
            "restrictive_word": any(m["direction"] == "restrictive" and m["sentence_categories"].get("restrictive")
                                    for m in ops),
            "directions": dict(Counter(m["direction"] for m in ops)),
            "same_sentence_conflict": any(m["same_sentence_conflict"] for m in ms),
            "defines_ai_term": any(d.ai_defined for d in defined
                                   if any(p.label == d.provision and p.section_label == sec.label for p in provs)),
        })
    return out


def detail(job: dict, idx: int, category: str, reason: str) -> dict:
    """Full record for one chosen section."""
    w = build_units._W
    provs, sections, defined, extra, mentions = _bill_parts(job)
    sec = sections[idx]
    finder, lex = w["f_final"], w["lex"]
    sentences = []
    for s0, s1 in sec.sentences:
        cues = [{"category": m.category, "word": m.word, "start": s0 + m.start, "end": s0 + m.end}
                for m in lex.find(sec.text[s0:s1])]
        sentences.append({"start": s0, "end": s1, "legal_effect": cues})
    ai = [{"term": t, "start": s, "end": e, "name_only": finder.is_name_only(sec.text, s, e)}
          for s, e, t in finder.ai_matches(sec.text, 0, None, finder.ai_terms + extra)]
    used = defs.terms_used(sec.text, defined)
    pid = job["package_id"]
    html_url, pdf_url, congress_url = links(pid)
    return {
        "id": f"{pid}#{sec.label}", "category": category, "selection_reason": reason,
        "bill": job["bill"], "package_id": pid, "title": job["title"], "tier": job["tier"],
        "section": sec.label, "heading": sec.heading,
        "links": {"govinfo_html": html_url, "govinfo_pdf": pdf_url, "congress_gov": congress_url},
        "text": sec.text,
        "sentences": sentences,
        "ai_terms": ai,
        "defined_terms": [{"term": d.name, "defined_in": d.provision, "ai_defined": d.ai_defined,
                           "definition_excerpt": d.definition[:300]} for d in used],
        "mentions": [{"sentence_start": m["spans"][0][0] if m["spans"] else None,
                      "classification": m["classification"], "readings": m["readings"],
                      "direction": m["direction"], "evidence": m.get("evidence", {})}
                     for m in mentions if m["section_index"] == idx],
        "label": LABEL,
    }


def main() -> int:
    bill_set = list(csv.DictReader((build_units.UNITS / "bill_set.csv").open(encoding="utf-8")))
    jobs = [{"bill": b["bill"], "package_id": b["package_id"], "title": b["title"], "tier": b["tier"]}
            for b in bill_set]
    demo = {b["bill"]: b for b in read_csv(ROOT / "data" / "processed" / "demo" / "bills.csv")}
    req = demo[REQUIRED_COMPETING]
    jobs.append({"bill": req["bill"], "package_id": req["package_id"], "title": req["title"], "tier": req["tier"]})

    summaries = [s for ss in pmap(summarize_bill, jobs, workers=default_workers(),
                                  initializer=build_units._init_worker) for s in ss]
    readable = [s for s in summaries if MIN_CHARS <= s["chars"] <= MAX_CHARS]
    rng = random.Random(SEED)
    used_bills: set[str] = set()
    picks: list[tuple[dict, str, str]] = []

    def pick(category: str, pool: list[dict], n: int, reason: str) -> None:
        pool = [s for s in pool if s["bill"] not in used_bills]
        for s in rng.sample(pool, min(n, len(pool))):
            picks.append((s, category, reason))
            used_bills.add(s["bill"])

    core = [s for s in readable if s["tier"] == "core AI bill" and s["bill"] not in NDAA]
    # Clean examples for the direction categories: every AI mention in the section is operative.
    clean = [s for s in core if set(s["classes"]) == {"operative"}]
    pick("competing_interpretations",
         [s for s in summaries if s["bill"] == REQUIRED_COMPETING and s["classes"].get("competing_interpretations")],
         1, "required example: resolution urging enactment, with operative wording in non-binding text")
    pick("buried_ndaa", [s for s in readable if s["bill"] in NDAA and s["classes"].get("operative")], 1,
         "operative AI provision inside a defense authorization bill where AI is under 5% of provisions")
    pick("restrictive", [s for s in clean if s["restrictive_word"]], 2,
         "operative AI mention with restrictive wording (shall not / may not / prohibit / unlawful)")
    pick("enabling", [s for s in clean if s["directions"].get("enabling")], 2,
         "operative AI mention with enabling wording (establish / authorize / grant / appropriated)")
    pick("study", [s for s in clean if s["directions"].get("studies")], 1,
         "operative AI mention that orders a study or report")
    pick("definitional", [s for s in readable if s["defines_ai_term"] and s["classes"].get("definitional")
                          and s["bill"] not in NDAA], 1, "definitions section that defines an AI term")
    pick("non_binding", [s for s in readable if s["classes"].get("non_binding") and not s["classes"].get("operative")
                         and s["bill"] not in NDAA], 1, "findings or sense-of-Congress text about AI")
    pick("competing_interpretations",
         [s for s in core if s["same_sentence_conflict"]], 1,
         "operative wording in the same sentence as a definitional, non-binding, or list reading")

    order = ["restrictive", "enabling", "study", "definitional", "non_binding", "competing_interpretations",
             "buried_ndaa"]
    picks.sort(key=lambda p: (order.index(p[1]), p[0]["bill"]))
    build_units._init_worker()
    records = [detail(s, s["section_index"], cat, reason) for s, cat, reason in picks]

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "label": LABEL, "generated_at": utc_now(),
        "source": "GovInfo bulk data, 119th Congress bill XML (public domain)",
        "notes": "Offsets are character positions in each section's `text`. legal_effect cues come from "
                 "config/legal_effect_lexicon.yaml (TORF-style categories). AI terms include terms the bill "
                 "defines using AI terms (prefixed 'defined:'). name_only marks AI terms inside proper names.",
        "sections": records,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"{'category':<26} {'bill':<12} {'section':<28} chars")
    for r in records:
        print(f"{r['category']:<26} {r['bill']:<12} {r['section'][:28]:<28} {len(r['text'])}")
    print(f"\nSaved {OUT.relative_to(ROOT)} ({len(records)} sections)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
