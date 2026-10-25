"""Per-bill JSON records for the vertical slice (data/bills/<bill>.json).

Each record carries the bill's metadata and source URLs and, for each AI unit (section):
text, sentence spans with legal-effect (TORF-style deontic) cues, AI term offsets, defined
terms used, rule-based mention classes, topic labels with evidence quotes and their offsets,
and an on_boundary flag: the section has a competing-interpretations mention or a label in
the review queue. Offsets are character positions in the section's `text`.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from navigator.parse import definitions as defs
from navigator.parse import text as bill_text
from navigator.parse.provisions import provisions
from navigator.slice import arbitration as arb
from navigator.slice import ids
from navigator.tagging.mentions import group_sections

# Bump when the bill JSON format changes; the loader (and any future LegiScan adapter) checks it.
SCHEMA_VERSION = "bill-json/1"


def load_labels(run_dirs: list[Path]) -> dict[str, list[dict]]:
    """unit_id -> label rows from the first run (in list order) that classified the unit."""
    out: dict[str, list[dict]] = {}
    for run in run_dirs:
        if not (run / "labels.jsonl").exists():
            continue
        classified = {json.loads(l)["unit_id"] for l in (run / "stage1.jsonl").open(encoding="utf-8")}
        rows = defaultdict(list)
        for line in (run / "labels.jsonl").open(encoding="utf-8"):
            lab = json.loads(line)
            rows[lab["unit_id"]].append({**lab, "run": run.name})
        for uid in classified:
            out.setdefault(uid, rows.get(uid, []))
    return out


def quote_span(quote: str, text: str) -> tuple[int, int] | None:
    """Offsets of a quote in the text, tolerant of whitespace and punctuation differences."""
    words = re.findall(r"\w+", quote)
    if len(words) < 2:
        return None
    m = re.search(r"\W+".join(map(re.escape, words)), text, re.IGNORECASE)
    return (m.start(), m.end()) if m else None


def bill_record(meta: dict, units: list[dict], labels: dict[str, list[dict]], w: dict, raw_root: Path) -> dict:
    """Build one bill's record. `w` is build_units' worker state (finders, lexicon, store)."""
    rec = w["store"].records[meta["package_id"]]
    root = bill_text.parse((raw_root / rec["path"]).read_bytes())
    provs = provisions(root)
    sections = group_sections(provs)
    defined = defs.extract(provs, w["ai"], w["unit"]["defined_terms"], tech=w["f_final"].tech,
                           is_name_only=w["f_final"].is_name_only)
    finder, lex = w["f_final"], w["lex"]
    node_ids = ids.section_ids(meta["id"], [(k, s.label) for k, s in enumerate(sections)])
    out_sections = []
    for u in sorted(units, key=lambda u: u["section_index"]):
        sec = sections[u["section_index"]]
        sentences = [{"start": s0, "end": s1,
                      "legal_effect": [{"category": m.category, "word": m.word, "start": s0 + m.start, "end": s0 + m.end}
                                       for m in lex.find(sec.text[s0:s1])]}
                     for s0, s1 in sec.sentences]
        unit_labels = labels.get(u["unit_id"])
        label_rows = []
        for lab in unit_labels or []:
            if not lab.get("code"):
                continue
            span = quote_span(lab.get("evidence_quote", ""), sec.text)
            label_rows.append({k: lab.get(k) for k in ("code", "cluster", "status", "confidence", "legal_effect",
                                                       "evidence_quote", "via", "model", "prompt_version",
                                                       "taxonomy_version", "timestamp", "run")}
                              | {"quote_start": span[0] if span else None, "quote_end": span[1] if span else None,
                                 "problems": lab.get("problems", [])})
        reasons = []
        if u["mention_classes"].get("competing_interpretations"):
            reasons.append("competing_interpretations mention (rule-based)")
        if any(l["status"] == "review" for l in label_rows):
            reasons.append("label in review queue")
        hit = arb.find(sec.text)
        out_sections.append({
            "id": node_ids[u["section_index"]], "source_ref": f"{meta['package_id']}#{u['section_index']}",
            "label": sec.label, "heading": sec.heading,
            "section_index": u["section_index"], "unit_id": u["unit_id"], "unit_rule": u["rule"],
            "classified": unit_labels is not None, "chars": len(sec.text), "text_sha256": u["text_sha256"],
            "text": sec.text, "sentences": sentences,
            "ai_terms": [{"term": t, "start": s, "end": e, "name_only": finder.is_name_only(sec.text, s, e)}
                         for s, e, t in finder.ai_matches(sec.text)],
            "defined_terms_used": [{"term": d.name, "defined_in": d.provision, "ai_defined": d.ai_defined,
                                    "definition_excerpt": d.definition[:300]} for d in defs.terms_used(sec.text, defined)],
            "mention_classes": u["mention_classes"], "directions": u["directions"],
            "arbitration_terms": {"title9": hit["title9"], "adr": hit["adr"]},
            "on_boundary": bool(reasons), "on_boundary_reasons": reasons,
            "labels": label_rows,
        })
    return {"schema_version": SCHEMA_VERSION, **meta,
            "source": {"bill_text": rec["source_url"], "retrieved_at": rec["retrieved_at"],
                       "content_hash": "sha256:" + rec["sha256"]},
            "sections": out_sections}
