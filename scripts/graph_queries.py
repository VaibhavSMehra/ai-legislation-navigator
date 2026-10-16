"""Test queries against the knowledge graph (data/processed/graph/graph.pkl).

1. Top 10 bills by AI sections: sections with a mentionsAI edge or a usesTerm/definesTerm edge
   to an AI-defined term, in each relevant bill's classification version.
2. Companion pairs (companionOf) where both bills are among the 499 relevant bills.
3. Relevant bills whose AI-defined terms appear in enforcement sections (Section.roles,
   set from headings by config/graph_schema.yaml section_roles).

Usage:
    python scripts/graph_queries.py
"""

from __future__ import annotations

import pickle
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "data" / "processed" / "graph" / "graph.pkl"


def main() -> int:
    g = pickle.loads(GRAPH.read_bytes())["graph"]
    bill_of_section = {}
    for b, d in g.nodes(data=True):
        if d["type"] == "Bill":
            for v in g.successors(b):
                for s in g.successors(v):
                    if g.nodes[s]["type"] == "Section":
                        bill_of_section[s] = b

    def is_ai_section(s: str) -> bool:
        for _, t, d in g.out_edges(s, data=True):
            if d["type"] == "mentionsAI":
                return True
            if d["type"] in ("usesTerm", "definesTerm") and g.nodes[t]["ai_defined"]:
                return True
        return False

    ai_sections = defaultdict(int)
    total_sections = defaultdict(int)
    for s, b in bill_of_section.items():
        total_sections[b] += 1
        ai_sections[b] += is_ai_section(s)

    print("1. Top 10 bills by AI sections")
    for b in sorted(ai_sections, key=lambda b: (-ai_sections[b], g.nodes[b]["label"]))[:10]:
        d = g.nodes[b]
        print(f"   {d['label']:<11} {ai_sections[b]:>4} of {total_sections[b]:>5} sections   {d['title'][:60]}")

    print("\n2. Companion pairs among the 499 relevant bills")
    seen = set()
    for u, v, d in g.edges(data=True):
        if d["type"] != "companionOf" or not (g.nodes[u]["relevant"] and g.nodes[v]["relevant"]):
            continue
        pair = tuple(sorted((g.nodes[u]["label"], g.nodes[v]["label"])))
        if pair not in seen:
            seen.add(pair)
            print(f"   {pair[0]:<11} {pair[1]:<11} Jaccard {d['jaccard']:.2f}  CRS identical: "
                  f"{'yes' if d['crs_identical'] else 'no '}  {g.nodes[u]['title'][:50]}")
    print(f"   {len(seen)} pairs")

    print("\n3. Bills whose AI-defined terms appear in enforcement sections")
    hits = defaultdict(set)
    for s, b in bill_of_section.items():
        if "enforcement" not in g.nodes[s].get("roles", []):
            continue
        for _, t, d in g.out_edges(s, data=True):
            if d["type"] == "usesTerm" and g.nodes[t]["ai_defined"]:
                hits[b].add((g.nodes[t]["name"], g.nodes[s]["label"]))
    for b in sorted(hits, key=lambda b: (-len(hits[b]), g.nodes[b]["label"])):
        terms = sorted({t for t, _ in hits[b]})
        secs = sorted({s for _, s in hits[b]})
        print(f"   {g.nodes[b]['label']:<11} terms: {', '.join(terms)[:70]:<70} in {', '.join(secs)[:40]}")
    print(f"   {len(hits)} bills")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
