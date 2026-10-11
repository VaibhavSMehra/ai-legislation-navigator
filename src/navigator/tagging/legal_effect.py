"""Rule-based legal-effect tagging of bill provisions. UNCALIBRATED AND ILLUSTRATIVE.

Inspired by a teammate's TORF framework. Each provision gets:
- effect words: lexicon matches by category (config/legal_effect_lexicon.yaml)
- operative: has an obligative, restrictive, generative, or extinctive cue and is
  not a definitions provision or findings, sense-of-Congress, or preamble text
- direction (operative provisions only), first rule that applies:
    restrictive  any restrictive or extinctive cue
    studies      an obligation plus study/report cues, with no generative cue
    enabling     any generative cue
    none         operative, but direction unclear (e.g. a bare "shall": word rules
                 can't tell a duty on regulated parties from an agency instruction)
- quote: a verbatim excerpt supporting the direction

These are keyword heuristics, not legal analysis, and are not validated against human labels.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from navigator.parse.keywords import Term, compile_pattern
from navigator.parse.provisions import Provision

BINDING = ("obligative", "restrictive", "generative", "extinctive")
QUOTE_CHARS = 300


@dataclass(frozen=True)
class EffectMatch:
    category: str
    word: str  # lexicon entry, e.g. "shall not"
    start: int
    end: int


class Lexicon:
    """Compiled legal-effect lexicon."""

    def __init__(self, cfg: dict) -> None:
        self.label: str = cfg["label"]
        entries = [(cat, word) for cat, words in cfg["categories"].items() for word in words]
        # Longest literal first, so "shall not" wins over "shall" at the same position.
        entries.sort(key=lambda e: len(e[1].rstrip("*")), reverse=True)
        self._entries = entries
        parts = []
        for i, (_, word) in enumerate(entries):
            pat = compile_pattern(word)
            if word == "may":
                pat = f"(?-i:{pat})"  # case-sensitive: skip the month "May"
            parts.append(f"(?P<g{i}>{pat})")
        self._regex = re.compile("|".join(parts), re.IGNORECASE)

        not_followed = cfg["may_rule"]["not_followed_by"]
        self._may_skip = re.compile(rf"\s+(?:{'|'.join(map(re.escape, not_followed))})\b", re.IGNORECASE)
        self._markers = re.compile("|".join(compile_pattern(p) for p in cfg["non_binding_markers"]), re.IGNORECASE)
        self._nb_headings = re.compile("|".join(compile_pattern(p) for p in cfg["non_binding_headings"]), re.IGNORECASE)
        self._studies = re.compile("|".join(compile_pattern(p) for p in cfg["studies"]), re.IGNORECASE)

    @classmethod
    def from_yaml(cls, path: Path) -> "Lexicon":
        return cls(yaml.safe_load(path.read_text(encoding="utf-8")))

    def find(self, text: str) -> list[EffectMatch]:
        """Non-overlapping lexicon matches in `text`, longest phrase first at each position."""
        out = []
        for m in self._regex.finditer(text):
            i = int(m.lastgroup[1:])
            cat, word = self._entries[i]
            if word == "may" and self._may_skip.match(text, m.end()):
                continue
            out.append(EffectMatch(cat, word, m.start(), m.end()))
        return out

    def non_binding_context(self, prov: Provision) -> bool:
        return (
            prov.kind == "whereas"
            or bool(self._nb_headings.search(prov.context))
            or bool(self._markers.search(prov.text))
        )

    def has_study_cue(self, text: str) -> bool:
        return bool(self._studies.search(text))


def _segments(text: str) -> list[tuple[int, int]]:
    """Rough sentence/clause spans. Legal text runs long, so split on ; and : too."""
    spans, start = [], 0
    for m in re.finditer(r"(?<=[.;:])\s+(?=[A-Z(])", text):
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return spans


def _clip(text: str, start: int, end: int, anchor: int) -> str:
    """Excerpt of text[start:end], at most QUOTE_CHARS long, centered near `anchor`."""
    if end - start > QUOTE_CHARS:
        lo = max(start, min(anchor - QUOTE_CHARS // 3, end - QUOTE_CHARS))
        hi = min(end, lo + QUOTE_CHARS)
        return ("…" if lo > start else "") + text[lo:hi].strip() + ("…" if hi < end else "")
    return text[start:end].strip()


def pick_quote(text: str, decisive: list[EffectMatch], ai_spans: list[tuple[int, int]]) -> str:
    """Verbatim excerpt: a clause with a decisive cue and an AI term, else the first decisive cue."""
    segs = _segments(text)
    for s, e in segs:
        for m in decisive:
            if s <= m.start < e and any(s <= a < e for a, _ in ai_spans):
                return _clip(text, s, e, m.start)
    if decisive:
        m = decisive[0]
        s, e = next((s, e) for s, e in segs if s <= m.start < e)
        return _clip(text, s, e, m.start)
    if ai_spans:
        a = ai_spans[0][0]
        s, e = next((s, e) for s, e in segs if s <= a < e)
        return _clip(text, s, e, a)
    return _clip(text, 0, len(text), 0)


def tag(prov: Provision, lexicon: Lexicon, ai_terms: list[Term]) -> dict | None:
    """Tag one provision, or return None if it has no AI term match."""
    ai_found = sorted({t.term for t in ai_terms for _ in t.finditer(f"{prov.context} {prov.text}")})
    if not ai_found:
        return None
    ai_spans = sorted(m.span() for t in ai_terms for m in t.finditer(prov.text))

    matches = lexicon.find(prov.text)
    by_cat = {c: [m for m in matches if m.category == c] for c in
              ("obligative", "restrictive", "generative", "extinctive", "clarificative", "non_binding")}
    # Definitions only say what words mean; nouns like "grant" there aren't legal effects.
    operative = (
        any(by_cat[c] for c in BINDING) and not prov.definitions and not lexicon.non_binding_context(prov)
    )

    if not operative:
        direction, decisive = "none", []
    elif by_cat["restrictive"] or by_cat["extinctive"]:
        direction, decisive = "restrictive", by_cat["restrictive"] + by_cat["extinctive"]
    elif by_cat["obligative"] and not by_cat["generative"] and lexicon.has_study_cue(prov.text):
        direction, decisive = "studies", by_cat["obligative"]
    elif by_cat["generative"]:
        direction, decisive = "enabling", by_cat["generative"]
    else:
        direction, decisive = "none", by_cat["obligative"]

    return {
        "section": prov.label,
        "heading": prov.heading,
        "subheading": prov.subheading,
        "kind": prov.kind,
        "definitions": prov.definitions,
        "ai_terms": ai_found,
        "effect_words": {c: sorted({m.word for m in ms}) for c, ms in by_cat.items() if ms},
        "operative": operative,
        "direction": direction,
        "quote": pick_quote(prov.text, sorted(decisive, key=lambda m: m.start), ai_spans),
    }
