"""Defined terms in bill text: extraction, AI-defined detection, and usage matching.

Bills define terms as "The term covered algorithm means ..." or "the terms artificial
intelligence and emerging technology have the meaning given ...". A term is AI-defined
when its definition text contains an AI term; such terms are then matched like AI terms
elsewhere in the same bill (defined-term propagation).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from navigator.parse.keywords import Term
from navigator.parse.provisions import Provision

_TERM_INTRO = re.compile(
    r"\b[Tt]he\s+terms?\s+(?P<names>.{2,200}?)\s+"
    r"(?:means|mean|includes|include|has\s+the\s+meaning|have\s+the\s+meanings?|refers?\s+to)\b"
)
_SPLIT_NAMES = re.compile(r"\s*,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+")
_QUOTES = "\"'“”‘’"
_MODAL = re.compile(r"\s+(?:shall|may|does|do|is|are|will)\b")
_BAD_NAME = re.compile(r"[.()\[\]:;0-9]|^(?:in|of|for|to|by|under)\s")
_QUALIFIER = re.compile(r",?\s+(?:with\s+respect\s+to|when\s+used|as\s+used|for\s+purposes\s+of|in\s+the\s+case\s+of)\b")


@dataclass(frozen=True)
class DefinedTerm:
    name: str
    provision: str  # label of the provision that defines it
    definition: str  # definition text, truncated
    ai_terms: tuple[str, ...]  # AI terms found in the definition (empty if not AI-defined)

    @property
    def ai_defined(self) -> bool:
        return bool(self.ai_terms)


def extract(provs: list[Provision], ai_terms: list[Term], cfg: dict, tech: re.Pattern | None = None,
            is_name_only: Callable[[str, int, int], bool] | None = None) -> list[DefinedTerm]:
    """Defined terms in document order, one entry per distinct name (first definition wins).

    A term is AI-defined when its definition has an AI term that is not just part of a proper
    name ("Center means the Artificial Intelligence Security Center" is not), and the definition
    is not a list of technologies ("technology includes AI, cybersecurity, cloud computing")
    with `tech` matching 2+ distinct items.
    """
    stop = {s.lower() for s in cfg.get("stoplist", [])}
    out: dict[str, DefinedTerm] = {}
    for p in provs:
        text = p.body_text
        intros = list(_TERM_INTRO.finditer(text))
        for k, m in enumerate(intros):
            end = intros[k + 1].start() if k + 1 < len(intros) else len(text)
            definition = text[m.end():end][: cfg.get("max_definition_chars", 2000)].strip()
            found = tuple(sorted({t.term for t in ai_terms for x in t.finditer(definition)
                                  if not (is_name_only and is_name_only(definition, x.start(), x.end()))}))
            if tech is not None and len({x.group(0).lower() for x in tech.finditer(definition)}) >= 2:
                found = ()  # a list of technologies, not an AI definition
            # "The term developer, with respect to a covered system, means" names only "developer";
            # "The term AI chatbot shall not include" names "AI chatbot".
            names = _MODAL.split(_QUALIFIER.split(m.group("names").split("—")[0])[0])[0]
            plural = m.group(0).lower().lstrip().startswith("the terms")
            for raw in (_SPLIT_NAMES.split(names) if plural else [names]):
                name = " ".join(raw.strip(_QUOTES + " ").split())
                key = name.lower()
                if (len(name) < cfg.get("min_chars", 4) or len(name.split()) > cfg.get("max_words", 8)
                        or _BAD_NAME.search(name) or key in stop or key in out):
                    continue
                out[key] = DefinedTerm(name, p.label, definition, found)
    return list(out.values())


def propagation_terms(defined: list[DefinedTerm], ai_terms: list[Term]) -> list[Term]:
    """Match patterns for AI-defined terms whose own name has no AI term (those already match)."""
    out = []
    for d in defined:
        if not d.ai_defined or any(True for t in ai_terms for _ in t.finditer(d.name)):
            continue
        words = r"\s+".join(re.escape(w) for w in d.name.split())
        out.append(Term(f"defined:{d.name}", re.compile(rf"(?<!\w){words}(?:s|es)?(?!\w)", re.IGNORECASE)))
    return out


def terms_used(text: str, defined: list[DefinedTerm]) -> list[DefinedTerm]:
    """Defined terms that appear in `text`."""
    out = []
    for d in defined:
        words = r"\s+".join(re.escape(w) for w in d.name.split())
        if re.search(rf"(?<!\w){words}(?:s|es)?(?!\w)", text, re.IGNORECASE):
            out.append(d)
    return out
