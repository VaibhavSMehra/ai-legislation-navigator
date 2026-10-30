"""Unit rules: which sections of a bill are AI units to classify. PRELIMINARY, RULE-BASED.

Moved out of scripts/build_units.py so the pipeline screens fetched bills with exactly the
same rules; build_units.py now calls `UnitRules.screen`. The steps are applied cumulatively
(see build_units.py for what each one adds):

  0 base  1 headings  2 name_only  3 amendatory  4 lead_in  5 other  6 defined  7 core_op  8 ghost_ai

`screen(provs, tier=...)`: build_units passes the bill's frozen tier (None for bills outside
the set, which skips step 7); the pipeline passes "auto", which computes the tier from the
final mention classes first (the same `tier()` rule) and then applies step 7.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from navigator.parse import definitions as defs
from navigator.parse.keywords import compile_pattern, compile_terms, load_terms
from navigator.tagging.ghost_ai import GhostMatcher
from navigator.tagging.legal_effect import Lexicon
from navigator.tagging.mentions import MentionFinder, _categories, group_sections, tier

ROOT = Path(__file__).resolve().parents[3]
STEPS = ["base", "headings", "name_only", "amendatory", "lead_in", "other", "defined", "core_op", "ghost_ai"]
OP = {"operative", "competing_interpretations"}
TOC = re.compile("table of contents", re.I)


def _units_from(mentions: list[dict], classes: set[str]) -> set[int]:
    return {m["section_index"] for m in mentions if m["classification"] in classes}


@dataclass
class Screen:
    sections: list
    excluded_heading: set[int]
    steps: list[set[int]]
    m_defined: list[dict]
    defined: list
    ghost: dict[int, dict] = field(default_factory=dict)          # section -> identified ghost AI match
    ghost_review: list[tuple[int, dict]] = field(default_factory=list)  # (section, low-confidence match)
    final_tier: str = ""

    @property
    def final(self) -> set[int]:
        return self.steps[-1]

    def first_step(self) -> dict[int, str]:
        out: dict[int, str] = {}
        for k, st in enumerate(self.steps):
            for idx in st:
                out.setdefault(idx, STEPS[k])
        return out

    def by_section(self) -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = {}
        for m in self.m_defined:
            out.setdefault(m["section_index"], []).append(m)
        return out

    def unit_fields(self, idx: int) -> dict:
        """What a unit records about section idx: mention classes, directions, AI terms and spans,
        defined terms used (and its ghost AI match, if that's how it qualified)."""
        s = self.sections[idx]
        ms = [m for m in self.by_section().get(idx, []) if m["classification"] != "name_only"]
        g = self.ghost.get(idx)
        return {
            "section": s.label, "section_index": idx, "heading": s.heading, "rule": self.first_step()[idx],
            "chars": len(s.text), "text_sha256": hashlib.sha256(s.text.encode()).hexdigest(),
            "mention_classes": dict(Counter(m["classification"] for m in ms)),
            "directions": dict(Counter(m["direction"] for m in ms if m["classification"] == "operative")),
            "ai_terms": sorted({t for m in ms for t in m["matched_terms"]}),
            # Ghost units have no AI term; their matched wording stands in so trimming centers on it.
            "ai_spans": [[a, b, t] for m in ms for a, b, t in m["spans"]] if not g else
                        [[*ref["span"], f"ghost:{ref['function']}"] for ref in g["references"]],
            "defined_terms_used": [{"term": d.name, "defined_in": d.provision, "ai_defined": d.ai_defined}
                                   for d in defs.terms_used(s.text, self.defined)],
            **({"ghost_ai": g} if g else {}),
            "text": s.text,
        }


class UnitRules:
    def __init__(self, root: Path = ROOT) -> None:
        self.demo = yaml.safe_load((root / "config" / "demo_rules.yaml").read_text(encoding="utf-8"))
        self.unit = yaml.safe_load((root / "config" / "unit_rules.yaml").read_text(encoding="utf-8"))
        self.lex = Lexicon.from_yaml(root / "config" / "legal_effect_lexicon.yaml")
        self.ai = compile_terms(load_terms(root / "config" / "terms.yaml"))
        step = lambda **o: MentionFinder(self.ai, self.lex, {**self.demo, **o})  # noqa: E731
        u = self.unit
        self.f_base = step()
        self.f_name = step(name_words=u["name_words"])
        self.f_amend = step(name_words=u["name_words"], binding_categories=u["binding_categories"])
        self.f_final = step(name_words=u["name_words"], binding_categories=u["binding_categories"], lead_in_carry=True)
        self.exclude = re.compile("|".join(compile_pattern(p) for p in u["exclude_section_headings"]), re.IGNORECASE)
        self.binding = tuple(u["binding_categories"])
        self.ghost = GhostMatcher.from_model()

    def screen(self, provs: list, tier_hint: str | None = None, title: str = "") -> Screen:
        """Apply the unit steps to a bill's provisions. tier_hint: the bill's tier, None (skip step 7)
        or "auto" (compute it, as for a bill no batch run has tiered)."""
        sections = group_sections(provs)
        excluded_heading = {k for k, s in enumerate(sections) if self.exclude.search(s.heading)}
        m_base = self.f_base.find(provs)
        m_name = self.f_name.find(provs)
        m_amend = self.f_amend.find(provs)
        m_final = self.f_final.find(provs)
        defined = defs.extract(provs, self.ai, self.unit["defined_terms"], tech=self.f_final.tech,
                               is_name_only=self.f_final.is_name_only)
        m_defined = self.f_final.find(provs, defs.propagation_terms(defined, self.ai))

        # Excluded headings (definitions, findings, sense of, purposes, short title) apply from step 1 on:
        # those sections are context, not provisions to classify.
        base = _units_from(m_base, OP)
        steps = [base, base - excluded_heading, _units_from(m_name, OP) - excluded_heading,
                 _units_from(m_amend, OP) - excluded_heading, _units_from(m_final, OP) - excluded_heading]
        steps.append(steps[-1] | (_units_from(m_final, {"other"}) - excluded_heading))
        steps.append(steps[-1] | (_units_from(m_defined, OP | {"other"}) - excluded_heading))

        # Classes under the final rules (keyword + defined terms), for tiering.
        classes = [m["classification"] for m in m_defined if m["classification"] != "name_only"]
        title_has_ai = any(True for t in self.ai for _ in t.finditer(title))
        ai_secs = {m["section_index"] for m in m_defined if m["classification"] != "name_only"}
        final_tier = tier(classes, title_has_ai, len(ai_secs) / max(len(provs), 1), self.demo["tiers"]["core_ai_share"])

        core_op = set()
        if (final_tier if tier_hint == "auto" else tier_hint) == "core AI bill":
            for k, s in enumerate(sections):
                if k in excluded_heading or TOC.search(s.heading):
                    continue
                if any(c in _categories(self.lex, s.text) for c in self.binding):
                    core_op.add(k)
        steps.append(steps[-1] | core_op)

        # Ghost AI language: sections that never name AI (neither our terms, the model's vocabulary, nor
        # a term the bill defines with an AI term) but describe an AI function. The model is matched per
        # provision, as it was built: across a whole section, a cue ("software") and a pattern
        # ("autonomous") co-occur by chance. A section qualifies through its best provision.
        ghost, ghost_review = {}, []
        ai_defined = defs.propagation_terms(defined, self.ai)
        rank = {"identified": 2, "review": 1}
        for k, s in enumerate(sections):
            if k in steps[-1] or k in excluded_heading or TOC.search(s.heading):
                continue
            if self.f_final.ai_matches(s.text) or self.f_final.ai_matches(s.text, terms=ai_defined) \
                    or self.ghost.names_ai(s.text):
                continue  # names AI: the keyword route already decided this section
            best = None
            for start, _end, prov in s.provisions:
                r = self.ghost.match(prov.body_text)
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
                ghost_review.append((k, found))
        steps.append(steps[-1] | set(ghost))
        return Screen(sections, excluded_heading, steps, m_defined, defined, ghost, ghost_review, final_tier)
