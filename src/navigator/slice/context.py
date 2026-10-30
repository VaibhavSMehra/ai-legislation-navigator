"""Load everything the slice needs (bills, ontology, graph) the same way for scripts, tests, and the app."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from rdflib import Graph

from navigator.slice import kg, loader
from navigator.slice.impact import ImpactMatcher
from navigator.slice.matcher import Matcher

ROOT = Path(__file__).resolve().parents[3]
PATHS = {
    "bills": ROOT / "data" / "bills",
    "ontology": ROOT / "ontology",
    "vocabulary": ROOT / "data" / "vocabulary.md",
    "extractions": ROOT / "data" / "processed" / "slice" / "extractions.json",
    "readings": ROOT / "data" / "processed" / "slice" / "readings.json",
    "summaries": ROOT / "data" / "processed" / "slice" / "bill_summaries.json",
    "decisions": ROOT / "data" / "review" / "decisions.ttl",
    "config": ROOT / "config" / "slice.yaml",
}


@dataclass
class SliceContext:
    graph: Graph
    bills: list[dict]
    jurisdictions: list[str]  # what's loaded, from the data
    config: dict
    matcher: Matcher


def load(paths: dict | None = None) -> SliceContext:
    p = {**PATHS, **(paths or {})}
    cfg = yaml.safe_load(p["config"].read_text(encoding="utf-8"))
    bills = loader.load_bills(p["bills"])
    matcher = Matcher.from_markdown(p["vocabulary"])
    g = kg.build(bills, p["ontology"], cfg["jurisdictions"], matcher,
                 extractions=p["extractions"], readings=p["readings"], decisions=p["decisions"],
                 impact=ImpactMatcher.from_markdown(p["vocabulary"]))
    return SliceContext(g, bills, loader.jurisdictions(bills), cfg, matcher)
