"""Compile term patterns from config/terms.yaml into word-bounded regexes.

Pattern syntax:
- Plain text matches as a whole phrase; any run of whitespace in the text matches a space.
- A trailing `*` lets the last word continue (e.g. `deepfake*` matches "deepfakes").
- `exclude` patterns veto matches inside them ("AI/AN" = American Indian / Alaska Native).
- Matching is case-insensitive unless the term sets `case_sensitive: true`. Short
  acronyms like "AI" need it, so "AI" doesn't match "ai" in other words or contexts.

Word boundaries use lookarounds rather than `\\b`, so patterns that end in
punctuation (like "A.I.") still require a non-word character on each side.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Term:
    term: str
    regex: re.Pattern
    exclude: re.Pattern | None = None  # matches starting inside these spans are ignored

    def finditer(self, text: str):
        """Yield matches, skipping any that start inside an excluded span (e.g. "AI/AN")."""
        spans = [m.span() for m in self.exclude.finditer(text)] if self.exclude else []
        for m in self.regex.finditer(text):
            if not any(s <= m.start() < e for s, e in spans):
                yield m


def load_terms(path: Path) -> list[dict]:
    """Load the [{term, query}] entries from a terms YAML file (moved from scripts/fetch_candidates.py)."""
    with Path(path).open(encoding="utf-8") as f:
        entries = yaml.safe_load(f)["terms"]
    for e in entries:
        if not e.get("term") or not e.get("query"):
            raise ValueError(f"{path}: every entry needs 'term' and 'query': {e!r}")
    return entries


def compile_pattern(pattern: str) -> str:
    prefix = pattern.endswith("*")
    words = pattern.rstrip("*").split()
    body = r"\s+".join(re.escape(w) for w in words)
    if prefix:
        body += r"\w*"
    return rf"(?<!\w){body}(?!\w)"


def compile_terms(entries: list[dict]) -> list[Term]:
    """Build one regex per term from its `patterns` list."""
    terms = []
    for e in entries:
        patterns = e.get("patterns")
        if not patterns:
            raise ValueError(f"term {e.get('term')!r} has no 'patterns'")
        flags = 0 if e.get("case_sensitive") else re.IGNORECASE
        exclude = e.get("exclude")
        terms.append(Term(
            e["term"],
            re.compile("|".join(compile_pattern(p) for p in patterns), flags),
            re.compile("|".join(compile_pattern(p) for p in exclude), flags) if exclude else None,
        ))
    return terms


def match_counts(text: str, terms: list[Term]) -> dict[str, int]:
    """Number of matches per term, omitting terms with none."""
    counts = {}
    for t in terms:
        n = sum(1 for _ in t.finditer(text))
        if n:
            counts[t.term] = n
    return counts
