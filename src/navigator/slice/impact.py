"""Arbitration impact terms (search vocabulary section 10): wording that changes how a dispute
is arbitrated, such as "pre-dispute arbitration agreement", "may not be waived", "draft award".

Each table row is one term with " / "-separated variants; a parenthetical is a note, not text
to match ("synthetic (as evidence)" matches "synthetic"). A row that describes a situation
rather than wording ("different state definitions of the same term") has no variants.

Context rule: many of these words are everywhere in AI bills ("developer", "civil penalty",
"effective date"), and they matter here only for arbitration. So a provision gets impact
mentions only if it also mentions arbitration or dispute resolution, or cites Title 9
(arbitration.ADR / arbitration.TITLE9).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from navigator.slice import arbitration as arb
from navigator.slice.matcher import slug, variant_pattern

NOT_WORDING = {"different state definitions of the same term"}


@dataclass(frozen=True)
class ImpactTerm:
    id: str  # same local name as the vocab.ttl node: arb-<slug>
    label: str
    group: str
    impact: str  # High | Medium
    why: str
    codes: tuple[str, ...]  # AAA code area, possibly empty
    variants: tuple[str, ...]


@dataclass
class ImpactMatch:
    term_id: str
    variant: str
    text: str
    start: int
    end: int


def term_id(label: str) -> str:
    return f"arb-{slug(label)[:60]}"


def parse_terms(vocabulary_md: Path) -> list[ImpactTerm]:
    terms, section, header = [], 0, []
    for line in vocabulary_md.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"^## (\d+)\.", line):
            section, header = int(m.group(1)), []
            continue
        if section != 10 or not line.startswith("|") or set(line) <= {"|", "-"}:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not header:
            header = cells
            continue
        row = dict(zip(header, cells))
        variants = () if row["Term"] in NOT_WORDING else tuple(
            v for v in (re.sub(r"\s*\([^)]*\)", "", p).strip() for p in row["Term"].split(" / ")) if v)
        codes = tuple(re.findall(r"\b[A-K]\d{2}\b|\bW\d{2}\b", row.get("AAA code area", "")))
        terms.append(ImpactTerm(term_id(row["Term"]), row["Term"], row["Group"], row["Impact"],
                                row["Why it matters"], codes, variants))
    return terms


class ImpactMatcher:
    def __init__(self, terms: list[ImpactTerm]) -> None:
        self.terms = {t.id: t for t in terms}
        self._pats = [(t, v, re.compile(variant_pattern(v), re.IGNORECASE)) for t in terms for v in t.variants]

    @classmethod
    def from_markdown(cls, path: Path) -> "ImpactMatcher":
        return cls(parse_terms(path))

    def match(self, text: str) -> list[ImpactMatch]:
        """Impact-term matches in `text`, or none if it doesn't mention arbitration (context rule)."""
        if not (arb.ADR.search(text) or arb.TITLE9.search(text)):
            return []
        found = [ImpactMatch(t.id, v, m.group(0), m.start(), m.end())
                 for t, v, rx in self._pats for m in rx.finditer(text)]
        # Keep the longest match where matches overlap ("pre-dispute arbitration agreement").
        found.sort(key=lambda m: (m.start, -(m.end - m.start)))
        out, last_end = [], -1
        for m in found:
            if m.start >= last_end:
                out.append(m)
                last_end = m.end
        return out
