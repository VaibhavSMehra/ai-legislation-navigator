"""Find provisions that amend Title 9 (Federal Arbitration Act) or address arbitration,
mediation, or other dispute resolution, and whether AI terms appear with them.

Patterns are whole-word and case-insensitive. "mediat*" is anchored at a word start, so
"immediately" and "intermediate" don't match.
"""

from __future__ import annotations

import re

TITLE9 = re.compile(
    r"title\s+9,\s+United\s+States\s+Code|\b9\s+U\.\s?S\.\s?C\.\s*\d|Federal\s+Arbitration\s+Act",
    re.IGNORECASE,
)
ADR = re.compile(
    r"(?<!\w)(?:arbitrat\w*|arbitral|mediation|mediator\w*|mediate[ds]?|alternative\s+dispute\s+resolution|"
    r"dispute\s+resolution|online\s+dispute\s+resolution)(?!\w)",
    re.IGNORECASE,
)


def find(text: str) -> dict:
    """Title 9 references and ADR terms in `text` (counts and the distinct matched words)."""
    t9 = [m.group(0) for m in TITLE9.finditer(text)]
    adr = [m.group(0).lower() for m in ADR.finditer(text)]
    return {"title9": t9, "adr": sorted(set(adr)), "adr_count": len(adr)}


def sentence_cooccurs(text: str, sentences: list[tuple[int, int]], ai_spans: list[tuple[int, int]]) -> list[str]:
    """Sentences containing both an ADR or Title 9 match and an AI term."""
    out = []
    for s0, s1 in sentences:
        sent = text[s0:s1]
        if (ADR.search(sent) or TITLE9.search(sent)) and any(s0 <= a < s1 for a, _ in ai_spans):
            out.append(sent.strip())
    return out
