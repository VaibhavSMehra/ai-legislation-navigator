"""Graph schema loading and rule-based validation (config/graph_schema.yaml).

Each rule in the schema's `validation_rules` names a check implemented here by `id`;
the schema decides which checks run, their severity, and their parameters.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

import networkx as nx
import yaml

from navigator.parse.keywords import compile_pattern


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def role_matchers(schema: dict) -> dict[str, re.Pattern]:
    return {role: re.compile("|".join(compile_pattern(p) for p in pats), re.IGNORECASE)
            for role, pats in schema.get("section_roles", {}).items()}


def _edges(g: nx.MultiDiGraph, etype: str):
    for u, v, k, d in g.edges(keys=True, data=True):
        if d["type"] == etype:
            yield u, v, d


def validate(g: nx.MultiDiGraph, schema: dict) -> list[dict]:
    """Run the schema's rules. Returns one result per rule: id, severity, violations, examples."""
    ntypes, etypes = schema["node_types"], schema["edge_types"]
    results = []
    for rule in schema["validation_rules"]:
        rid, bad = rule["id"], []
        if rid == "endpoint_types":
            for u, v, k, d in g.edges(keys=True, data=True):
                spec = etypes.get(d["type"])
                if spec is None or g.nodes[u]["type"] != spec["from"] or g.nodes[v]["type"] != spec["to"]:
                    bad.append(f"{d['type']}: {u} -> {v}")
        elif rid == "required_properties":
            for n, d in g.nodes(data=True):
                missing = [p for p in ntypes[d["type"]]["required"] if d.get(p) in (None, "")]
                if missing:
                    bad.append(f"{n}: missing {missing}")
        elif rid == "one_parent":
            # child: which end of the edge is the child ("to" for hasVersion, "from" for topicInCluster).
            end = rule.get("child", "to")
            parents = Counter(v if end == "to" else u for u, v, _ in _edges(g, rule["edge"]))
            child_type = etypes[rule["edge"]][end]
            for n, d in g.nodes(data=True):
                if d["type"] == child_type and parents[n] != 1:
                    bad.append(f"{n}: {parents[n]} {rule['edge']} parents")
        elif rid == "defined_somewhere":
            defined = {v for u, v, _ in _edges(g, "definesTerm")}
            bad = [n for n, d in g.nodes(data=True) if d["type"] == "DefinedTerm" and n not in defined]
        elif rid == "companion_chambers":
            for u, v, _ in _edges(g, "companionOf"):
                if {g.nodes[u]["type_code"][0], g.nodes[v]["type_code"][0]} != {"h", "s"}:
                    bad.append(f"{u} <-> {v}")
        elif rid == "topic_in_assigned_cluster":
            for u, v, _ in _edges(g, "hasTopic"):
                if g.nodes[v]["cluster"] not in (g.nodes[u].get("assigned_clusters") or []):
                    bad.append(f"{u} -> {v}")
        elif rid == "companion_topic_overlap":
            topics = defaultdict(set)
            for u, v, _ in _edges(g, "hasTopic"):
                for bill in g.predecessors(next(iter(g.predecessors(u)))):  # Section <- Version <- Bill
                    topics[bill].add(v)
            for u, v, _ in _edges(g, "companionOf"):
                if topics[u] and topics[v] and not (topics[u] & topics[v]):
                    bad.append(f"{u} <-> {v}")
        else:
            bad = [f"unknown rule id {rid!r}"]
        results.append({"id": rid, "severity": rule["severity"], "description": rule["description"],
                        "violations": len(bad), "examples": bad[:5]})
    return results
