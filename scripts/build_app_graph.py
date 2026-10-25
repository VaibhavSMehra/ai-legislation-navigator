"""Build the app's knowledge graph once and save it; the web app only loads the result.

Writes:
  data/graph.ttl             full graph with AAA code titles. LOCAL ONLY, gitignored.
  data/graph.public.ttl.gz   codes-only copy for hosted builds (no taxonomy text). Committed,
                             so a Docker build from the repo has a graph to serve.

SHACL validation (ontology/shapes.ttl) runs here and nowhere else: the running app doesn't
depend on pyshacl. The build fails if the shapes don't conform or if any taxonomy text is
found in the public copy.

Usage:
    python scripts/build_app_graph.py              # official links checked once, cached
    python scripts/build_app_graph.py --recheck    # request every official link again
    python scripts/build_app_graph.py --no-check   # skip link checks (offline)
"""

from __future__ import annotations

import argparse
import gzip
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402
from rdflib import Graph  # noqa: E402

from navigator.slice import context, graph_build, loader, public  # noqa: E402

PATHS = {**context.PATHS,
         "readings_fixture": ROOT / "data" / "fixtures" / "readings.json",
         "url_checks": ROOT / "data" / "processed" / "url_checks.json",
         "graph": ROOT / "data" / "graph.ttl",
         "public_graph": ROOT / "data" / "graph.public.ttl.gz"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--recheck", action="store_true", help="request every official link again")
    ap.add_argument("--no-check", action="store_true", help="don't request official links")
    args = ap.parse_args()

    cfg = yaml.safe_load(PATHS["config"].read_text(encoding="utf-8"))
    bills = loader.load_bills(PATHS["bills"])
    checks = None
    if not args.no_check:
        pages = [l["page"] for b in bills if (l := graph_build.bill_links(b))]
        checks = graph_build.check_urls(pages, PATHS["url_checks"], recheck=args.recheck)
    g = graph_build.build(bills, PATHS, cfg["jurisdictions"], checks)

    from pyshacl import validate
    conforms, _, text = validate(g, shacl_graph=str(PATHS["ontology"] / "shapes.ttl"), inference="rdfs")
    if not conforms:
        print(text[:3000])
        print("SHACL: does not conform; nothing written.")
        return 1

    pub = public.strip_taxonomy(g)
    taxonomy = Graph().parse(PATHS["ontology"] / "aaa_codes.ttl")
    if leaked := public.leaks(pub, taxonomy):
        print(f"Public graph would leak {len(leaked)} taxonomy strings; nothing written.")
        return 1

    PATHS["graph"].write_text(g.serialize(format="turtle"), encoding="utf-8", newline="\n")
    with gzip.open(PATHS["public_graph"], "wt", encoding="utf-8", newline="\n") as f:
        f.write(pub.serialize(format="turtle"))
    statuses = {}
    for c in (checks or {}).values():
        statuses[c["status"]] = statuses.get(c["status"], 0) + 1
    print(f"{len(bills)} bills, {len(g)} triples (public copy {len(pub)}). SHACL conforms. Leak check passed.")
    print(f"Official links: {sum(1 for b in bills if graph_build.bill_links(b))}/{len(bills)} resolved; "
          f"check statuses {statuses or 'not checked'}")
    print(f"Wrote {PATHS['graph'].relative_to(ROOT)} (local only) and {PATHS['public_graph'].relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
