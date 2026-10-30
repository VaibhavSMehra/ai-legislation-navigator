"""What a question is specifically about, checked against the loaded text.

A long question ("Find every federal law requiring arbitrators to disclose the exact model and
prompt used...") is answered by topic codes and retrieval, which find related sections even when
nothing loaded does what was asked. This module keeps the answer honest:

  key_terms     the question's distinctive words, stemmed ("patentability" -> "patent"), minus
                request and filler words (FILLER) and generic AI words
  absent        key terms no loaded section contains: "None of the loaded bills mentions patents."
  requirement   the clause after "requiring / that require / mandating / must" ("arbitrators to
                disclose the exact model and prompt used"); `best_cover` finds the sections
                containing the most of its key terms, so the answer can say no section has all of
                them and name the closest
  relevance     sections ranked by how many key terms they contain (ties by retrieval score)

Matching is on whole words after the same stemming, so "prompt" never matches "promptly".
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from navigator.slice.semantic import STOP

FILLER = set("""
about above according actually after again against ai also always amount any anything apply applies appear
appearance artificial ask asked assist assisted assisting attorney attorneys aware based become before being
below best between both bring business case certain clear clearly closest could currently database detail
details draft drafting each effect else even ever every exact exist exists explain fact federal find follow
following found generate generated generative guidance help here however illinois important include
including incorporate information intelligence internal just know law laws legislation let like list look
make many may me might more most much must my need needed next non-legislative none now official one only
other our out over own plain please policy present presented proposed provide question questions really
relevant research rule rules run say see separate should show similar since small so some source sources
specific still such suspect take tell than that their them then there these they thing things think this
those through time topic under until upon use used uses using very want way we well what whatever when
whenever where whether which while who whom whose why will with within without would year years yet you your
california statute statutes bill bills pending existing current state states congress act acts cite took requiring provision provisions section sections
""".split())

_WORD = re.compile(r"[a-z][a-z'-]+")
_SUFFIXES = ("abilities", "ability", "ibility", "ations", "ation", "ments", "ment", "ities", "ity", "ings",
             "ing", "ies", "ures", "ure", "ers", "er", "ed", "es", "s", "e")  # disclose/disclosure/disclosed -> disclos
REQUIREMENT = re.compile(r"\b(?:requiring|requires?|that\s+requires?|mandating|mandates?|obligat\w+|forcing|"
                         r"compelling)\s+(.+?)(?:[.?!]|$)", re.I)


def stem(w: str) -> str:
    w = w.lower().strip("'-")
    for suf in _SUFFIXES:
        if len(w) - len(suf) >= 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def key_terms(text: str) -> list[tuple[str, str]]:
    """(stem, surface word) for the distinctive words of `text`, in order, without repeats."""
    out, seen = [], set()
    for w in _WORD.findall(text.lower()):
        w = w.strip("'-")
        if len(w) < 4 or w in STOP or w in FILLER or "-" in w and w.split("-", 1)[0] in {"ai", "non"}:
            continue
        s = stem(w)
        if s not in seen and s not in FILLER:
            seen.add(s)
            out.append((s, w))
    return out


def requirement(question: str) -> str:
    m = REQUIREMENT.search(question)
    return m.group(1).strip() if m else ""


@dataclass
class Focus:
    """Stemmed word sets per loaded section."""

    stems: dict[str, set[str]] = field(default_factory=dict)

    @classmethod
    def build(cls, texts: dict[str, str]) -> "Focus":
        return cls({pid: {stem(w) for w in _WORD.findall(t.lower())} for pid, t in texts.items()})

    def df(self, s: str) -> int:
        return sum(s in ws for ws in self.stems.values())

    def absent(self, terms: list[tuple[str, str]]) -> list[str]:
        return [w for s, w in terms if self.df(s) == 0]

    def covers(self, pid: str, terms: list[tuple[str, str]]) -> list[str]:
        ws = self.stems.get(pid, set())
        return [w for s, w in terms if s in ws]

    def weight(self, pid: str, terms: list[tuple[str, str]], boost: set[str] = frozenset(), factor: float = 3.0) -> float:
        """Sum of the key terms' rarity (IDF) in this section: "deepfake" (2 sections) counts for
        far more than "court" (35). Terms in `boost` (the AI terms the question names) count
        `factor` times: they are what the question is about, the rest is context."""
        ws, n = self.stems.get(pid, set()), max(len(self.stems), 1)
        return sum(math.log(n / self.df(s)) * (factor if s in boost else 1.0) for s, _ in terms if s in ws)

    def best_cover(self, terms: list[tuple[str, str]], candidates=None) -> tuple[list[str], int]:
        """(sections covering the question's key terms best, by rarity: "arbitrators" (2 sections)
        outweighs "model"; how many terms the best one contains)."""
        pool = [p for p in (candidates if candidates is not None else self.stems) if p in self.stems]
        scored = {pid: self.weight(pid, terms) for pid in pool}
        if not scored or max(scored.values()) == 0:
            return [], 0
        top = max(scored.values())
        best = sorted(p for p, w in scored.items() if w == top)
        return best, len(self.covers(best[0], terms))
