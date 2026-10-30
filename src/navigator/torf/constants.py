"""TORF constants from config/torf_constants.yaml (gitignored; see config/torf_constants.example.yaml).

`load()` returns None when the file is missing or TORF=off, and the rest of the system then
behaves as if TORF were not installed. The values are never logged or written to shared outputs;
the audit log (local, gitignored) records them with a hash so a run can be reproduced.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "config" / "torf_constants.yaml"


@dataclass(frozen=True)
class Modal:
    phrase: str
    category: str
    iota: float

    @property
    def words(self) -> tuple[str, ...]:
        return tuple(self.phrase.split())


@dataclass(frozen=True)
class Choice:
    """One admissible constant for a context-sensitive operator: a beta (it acts like a verb) or
    an iota (it acts like a modal), with a confidence weight and a plain-language reading."""

    reading: str
    weight: float
    beta: float | None = None
    iota: float | None = None


@dataclass
class Constants:
    version: str
    source: str
    preliminary: bool
    modals: list[Modal]
    default_iota: float
    negated_subject: dict[str, str]
    verb_beta: dict[str, tuple[str, float, bool]]  # lemma -> (type, beta, extended)
    decay: float
    zones: list[tuple[str, float, float]]
    neutral_band: float
    priority: float
    epsilon: float
    theta: float
    coverage_cap: int
    rank_by: str
    scope_weights: tuple[float, float]
    qualifier_weights: tuple[float, float]
    context_sensitive: dict[str, list[Choice]] = field(default_factory=dict)
    raw: dict = field(default_factory=dict, repr=False)

    def modal(self, phrase: str) -> Modal | None:
        return next((m for m in self.modals if m.phrase == phrase), None)

    def zone(self, ti: float) -> str:
        for name, lo, hi in self.zones:
            if lo < ti <= hi or (ti == lo == -math.inf):
                return name
        return self.zones[-1][0]

    def side(self, ti: float) -> int:
        """+1 generative, -1 restrictive, 0 neutral (Methods 2.6: the materiality divide)."""
        return 0 if abs(ti) < self.neutral_band else (1 if ti > 0 else -1)

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.raw, sort_keys=True, default=str).encode()).hexdigest()[:16]


def from_dict(d: dict) -> Constants:
    vb = {}
    for c in d["verb_classes"]:
        for lemma in c.get("lemmas", []):
            vb[lemma] = (c["type"], float(c["beta"]), False)
        for lemma in c.get("extended", []):
            vb.setdefault(lemma, (c["type"], float(c["beta"]), True))
    modals = sorted((Modal(m["phrase"].lower(), m.get("category", ""), float(m["iota"])) for m in d["modals"]),
                    key=lambda m: -len(m.words))  # longest phrase first: "shall not" before "shall"
    cs = {e["phrase"].lower(): [Choice(c["reading"], float(c["weight"]), c.get("beta"), c.get("iota"))
                                for c in e["choices"]] for e in d.get("context_sensitive", [])}
    sw, qw = d["scope_weights"], d["qualifier_weights"]
    return Constants(
        version=str(d.get("version", "")), source=str(d.get("source", "")), preliminary=bool(d.get("preliminary", True)),
        modals=modals, default_iota=float(d["default_iota"]), negated_subject=dict(d.get("negated_subject", {})),
        verb_beta=vb, decay=float(d["decay"]),
        zones=[(z["name"], float(z["min"]), float(z["max"])) for z in d["zones"]],
        neutral_band=float(d["neutral_band"]), priority=float(d["priority"]), epsilon=float(d["epsilon"]),
        theta=float(d["theta"]), coverage_cap=int(d["coverage_cap"]), rank_by=str(d.get("rank_by", "confidence")),
        scope_weights=(float(sw["parsed"]), float(sw["alternative"])),
        qualifier_weights=(float(qw["last_item"]), float(qw["every_item"])),
        context_sensitive=cs, raw=d)


def load(path: Path = PATH) -> Constants | None:
    if os.environ.get("TORF", "").lower() == "off" or not path.exists():
        return None
    return from_dict(yaml.safe_load(path.read_text(encoding="utf-8")))
