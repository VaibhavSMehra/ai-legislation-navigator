"""Signal-aware AI term matcher over the search vocabulary (data/vocabulary.md).

Signal rules (AI Search Vocabulary, "Purpose and how to use this list"):
  Strong    identifies AI on its own; one match flags the text
  Moderate  counts only with a second, different Strong or Moderate concept in the same text
  Context   counts only when a Strong or Moderate term counts in the same text
  Watch     common false positive; counts only beside a Strong term, never alone

False-positive rules (section 9). Most are enforced by the vocabulary itself: matching is
whole-word, and ambiguous words appear only inside multi-word variants ("deep learning",
"synthetic media", "facial recognition", "transformer model", "AI agent"), so "deep sea",
"synthetic turf", "union recognition", and "insurance agent" never match. The rest are rules here:
  AI_CASE      "AI" is matched case-sensitively and never inside other words (AID, FAIR, MAIL)
  AI_AN        "AI/AN" (American Indian / Alaska Native) is not AI
  AI_CONFIRM   a match that relies on the abbreviation "AI" counts only if the bill also says
               "artificial intelligence" or cites the federal definition (15 U.S.C. 9401(3))
  ML_LLM       "ML" and "LLM" count only with "model(s)" or "system(s)" right after them
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SIGNALS = ("Strong", "Moderate", "Context", "Watch")
_ACRONYM = re.compile(r"^(?:[A-Z]{2,5}|[A-Z](?:\.[A-Z])+\.?|GenAI)$")
_AI_TOKEN = re.compile(r"(?<![\w-])(?:AI|A\.I\.?)(?![\w])")
_CONFIRM = re.compile(r"artificial[\s-]+intelligence|15\s+U\.S\.C\.\s+9401", re.IGNORECASE)
_AI_AN = re.compile(r"AI/AN")
_ML_LLM_NEXT = re.compile(r"\s+(?:models?|systems?)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Concept:
    id: str
    label: str
    variants: tuple[str, ...]
    relation: str
    signal: str
    section: int


@dataclass
class Match:
    concept_id: str
    label: str
    variant: str
    text: str
    start: int
    end: int
    signal: str
    relation: str
    counted: bool = False
    reason: str = ""


@dataclass
class MatchResult:
    flags: bool
    matches: list[Match] = field(default_factory=list)

    @property
    def counted(self) -> list[Match]:
        return [m for m in self.matches if m.counted]


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _token_pattern(tok: str, last: bool) -> str:
    if tok.startswith("A.I") or re.fullmatch(r"[A-Z](?:\.[A-Z])+\.?", tok):
        return re.escape(tok.rstrip(".")) + r"\.?"
    pat = re.escape(tok)
    if last and tok[-1:].isalpha():
        pat += r"(?:s|es)?"  # plurals: deepfakes, models
    if _ACRONYM.match(tok):
        return f"(?-i:{pat})"  # AI, ML, LLM, NLP, ADS: case-sensitive
    return pat


def variant_pattern(variant: str) -> str:
    """Whole-word pattern; words may be separated by spaces or hyphens ("artificial-intelligence")."""
    toks = [t for t in re.split(r"[\s\-]+", variant) if t]
    body = r"[\s\-]+".join(_token_pattern(t, k == len(toks) - 1) for k, t in enumerate(toks))
    return rf"(?<![\w]){body}(?![\w])"


class Matcher:
    def __init__(self, concepts: list[Concept]) -> None:
        self.concepts = concepts
        self._pats = [(c, v, re.compile(variant_pattern(v), re.IGNORECASE)) for c in concepts for v in c.variants]

    @classmethod
    def from_markdown(cls, path: Path) -> "Matcher":
        return cls(parse_vocabulary_md(path))

    def _raw(self, text: str) -> list[Match]:
        found = []
        for c, v, rx in self._pats:
            for m in rx.finditer(text):
                if v in ("ML", "LLM") and not _ML_LLM_NEXT.match(text, m.end()):
                    continue  # ML_LLM
                if _AI_AN.match(text, m.start()):
                    continue  # AI_AN
                found.append(Match(c.id, c.label, v, m.group(0), m.start(), m.end(), c.signal, c.relation))
        # Keep the longest match where matches overlap ("AI-enabled" over "AI").
        found.sort(key=lambda x: (x.start, -(x.end - x.start)))
        kept: list[Match] = []
        for f in found:
            if any(f.start < k.end and k.start < f.end for k in kept):
                continue
            kept.append(f)
        return kept

    def match(self, text: str, bill_text: str | None = None) -> MatchResult:
        """Match `text` (a provision). `bill_text` is the whole bill, for the AI_CONFIRM rule."""
        ms = self._raw(text)
        confirmed = bool(_CONFIRM.search(bill_text if bill_text is not None else text))
        for m in ms:
            if _AI_TOKEN.search(m.text) and not confirmed:
                m.reason = "AI abbreviation not confirmed elsewhere in the bill"
        live = [m for m in ms if not m.reason]
        strong = [m for m in live if m.signal == "Strong"]
        moderate = [m for m in live if m.signal == "Moderate"]
        for m in strong:
            m.counted = True
        for m in moderate:
            others = {x.concept_id for x in strong + moderate if x.concept_id != m.concept_id}
            m.counted = bool(others)
            m.reason = "" if m.counted else "Moderate needs a second term"
        anchor = any(m.counted for m in strong + moderate)
        for m in live:
            if m.signal == "Context":
                m.counted, m.reason = anchor, "" if anchor else "Context never counts alone"
            elif m.signal == "Watch":
                m.counted, m.reason = bool(strong), "" if strong else "Watch: needs a Strong term"
        return MatchResult(flags=anchor, matches=ms)


def parse_vocabulary_md(path: Path) -> list[Concept]:
    """Concepts from the section 1-8 tables of data/vocabulary.md."""
    concepts, section = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"^## (\d+)\.", line):
            section = int(m.group(1))
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not (1 <= section <= 8) or len(cells) < 6 or cells[0] in ("Term", "---") or set(cells[0]) <= {"-"}:
            continue
        term, variants, relation, signal = cells[0], cells[1], cells[2], cells[3]
        if signal not in SIGNALS:
            continue
        vs = tuple(v.strip() for v in variants.split(";") if v.strip())
        concepts.append(Concept(f"vocab:{slug(vs[0])}", vs[0], vs, relation, signal, section))
    return concepts
