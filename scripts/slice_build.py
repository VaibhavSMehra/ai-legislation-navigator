"""Build and check the vertical-slice knowledge graph.

Subcommands:
  ontology   write ontology/aaa_codes.ttl (from data/codebook.txt; CONFIDENTIAL, gitignored)
             and ontology/vocab.ttl (from data/vocabulary.md)
  validate   build the graph from data/bills/ and run the SHACL shapes (ontology/shapes.ttl)

Usage:
    python scripts/slice_build.py ontology
    python scripts/slice_build.py validate
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rdflib import RDF  # noqa: E402

from navigator.slice import context  # noqa: E402
from navigator.slice import ontology as onto  # noqa: E402


def cmd_ontology(_args) -> int:
    onto.write(onto.build_aaa_codes(ROOT / "data" / "codebook.txt"), ROOT / "ontology" / "aaa_codes.ttl",
               "# CONFIDENTIAL: AAA taxonomy as SKOS, generated from data/codebook.txt. Gitignored: never commit.\n")
    onto.write(onto.build_vocab(ROOT / "data" / "vocabulary.md"), ROOT / "ontology" / "vocab.ttl",
               "# AI search vocabulary as SKOS, generated from data/vocabulary.md by scripts/slice_build.py.\n")
    for name in ("nav.ttl", "aaa_codes.ttl", "vocab.ttl", "shapes.ttl"):
        print(f"ontology/{name}: {onto.version_of(ROOT / 'ontology' / name)}")
    return 0


def cmd_validate(_args) -> int:
    from pyshacl import validate

    ctx = context.load()
    g = ctx.graph
    types = Counter(str(o).rsplit("#", 1)[-1] for o in g.objects(None, RDF.type)
                    if str(o).startswith(str(onto.NAV)))
    print(f"{len(ctx.bills)} bills, jurisdictions loaded: {ctx.jurisdictions}; {len(g)} triples")
    print("instances:", {k: types[k] for k in ("Bill", "Provision", "TopicAssignment", "DeonticTag",
                                              "ConceptMention", "Actor", "RegulatedConcept", "Reading", "Span")})
    conforms, _, text = validate(g, shacl_graph=str(ROOT / "ontology" / "shapes.ttl"), inference="rdfs")
    print("SHACL conforms:", conforms)
    if not conforms:
        print(text[:3000])
    return 0 if conforms else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ontology")
    sub.add_parser("validate")
    args = parser.parse_args()
    return {"ontology": cmd_ontology, "validate": cmd_validate}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
