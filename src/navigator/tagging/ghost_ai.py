"""Ghost AI language: provisions that describe what an AI system does without ever naming AI.

PRELIMINARY, RULE-BASED. Initial settings from the Ghost AI language model V3.3.2
(navigator-models/), to be tuned through accuracy testing and reviewer decisions.

The keyword route (config/terms.yaml) finds provisions that name AI. This is the second route:
it reads the model's functional patterns, context cues and named-AI vocabulary from
navigator-models/ghost-ai-patterns.ttl (the model stays the single source of truth; edit
navigator-models/tools/make_patterns.py and regenerate) and applies the model's rules:

  names AI     a Strong or Moderate named-AI term in the text (the model's vocabulary), or a
               match from our own AI terms when the caller passes `names_ai=True`
  functions    each AI function counts once, keeping a Strong pattern over a Moderate one
  confidence   Low   if any weakening cue (actuarial tables, a calculator, a human decides, ...)
               High  if 2+ distinct functions, or a Strong pattern plus a strengthening cue
               Low   otherwise
  category     "named"       names AI, so the keyword route already covers it
               "identified"  ghost AI language, High confidence
               "review"      ghost AI language, Low confidence: goes to a reviewer
               "none"        no AI by name or by function

This mirrors run_matcher() and the reasoner's classes in navigator-models/tools/build.py;
tests/test_ghost_ai.py checks both agree on the model's test sentences.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import RDF, Graph, Namespace

GHOST = Namespace("https://navigator.example.org/ont/ghost-ai#")
MODEL_DIR = Path(__file__).resolve().parents[3] / "navigator-models"


def _local(uri) -> str:
    return str(uri).split("#")[-1]


@dataclass(frozen=True)
class Reference:
    """One AI function found in a text, with the wording that matched."""

    function: str   # e.g. "LearnsFromData"
    pattern: str    # e.g. "pattern_learns_from_data"
    signal: str     # "Strong" | "Moderate"
    matched: str
    span: tuple[int, int]


@dataclass
class GhostResult:
    category: str                          # identified | review | named | none
    names: list[str] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    confidence: str = ""                   # High | Low | "" when no function matched
    reason: str = ""
    strengthening: list[str] = field(default_factory=list)
    weakening: list[str] = field(default_factory=list)

    @property
    def functions(self) -> list[str]:
        return [r.function for r in self.references]

    def as_dict(self) -> dict:
        return {"category": self.category, "confidence": self.confidence, "reason": self.reason,
                "names": self.names, "functions": self.functions,
                "references": [{"function": r.function, "pattern": r.pattern, "signal": r.signal,
                                "matched": r.matched, "span": list(r.span)} for r in self.references],
                "strengthening_cues": self.strengthening, "weakening_cues": self.weakening}


class GhostMatcher:
    """The model's matcher, compiled once from its Turtle files."""

    def __init__(self, graph: Graph) -> None:
        def compiled(cls):
            # Case-insensitive like the model; case-sensitive parts (the bare "AI") use (?-i:...).
            return sorted((_local(s), re.compile(str(graph.value(s, GHOST.regex)), re.IGNORECASE))
                          for s in graph.subjects(RDF.type, cls))
        self.names = compiled(GHOST.NameTerm)
        self.strong_cues = compiled(GHOST.StrengtheningCue)
        self.weak_cues = compiled(GHOST.WeakeningCue)
        self.patterns = [(pid, rx, _local(graph.value(GHOST[pid], GHOST.signalsFunction)),
                          _local(graph.value(GHOST[pid], GHOST.hasSignal)))
                         for pid, rx in compiled(GHOST.FunctionalPattern)]
        if not (self.names and self.patterns):
            raise ValueError("no ghost AI patterns loaded; regenerate ghost-ai-patterns.ttl")

    @classmethod
    def from_model(cls, model_dir: Path = MODEL_DIR) -> "GhostMatcher":
        g = Graph()
        for f in ("ghost-ai.ttl", "ghost-ai-patterns.ttl"):
            g.parse(model_dir / f, format="turtle")
        return cls(g)

    def names_ai(self, text: str) -> list[str]:
        return [m.group(0) for _, rx in self.names for m in [rx.search(text)] if m]

    def match(self, text: str, names_ai: bool = False) -> GhostResult:
        """Classify one provision's text. `names_ai`: the caller's own AI terms already matched."""
        names = self.names_ai(text)
        hits: dict[str, Reference] = {}
        for pid, rx, fn, sig in self.patterns:
            m = rx.search(text)
            if m and (fn not in hits or (hits[fn].signal != "Strong" and sig == "Strong")):
                hits[fn] = Reference(fn, pid, sig, m.group(0), m.span())
        refs = [hits[f] for f in sorted(hits)]
        strong = [c for c, rx in self.strong_cues if rx.search(text)]
        weak = [c for c, rx in self.weak_cues if rx.search(text)]
        out = GhostResult("none", names, refs, strengthening=strong, weakening=weak)
        if refs:
            if weak:
                out.confidence, out.reason = "Low", "a weakening cue points to a non-AI tool"
            elif len(refs) >= 2:
                out.confidence, out.reason = "High", f"{len(refs)} distinct AI functions"
            elif any(r.signal == "Strong" for r in refs) and strong:
                out.confidence, out.reason = "High", "a Strong pattern with a strengthening cue"
            else:
                out.confidence, out.reason = "Low", "a single pattern without enough supporting context"
        if names or names_ai:
            out.category = "named"
        elif refs:
            out.category = "identified" if out.confidence == "High" else "review"
        return out
