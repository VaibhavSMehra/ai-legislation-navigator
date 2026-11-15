"""The persistent graph: pyoxigraph at data/graph.oxigraph, one named graph per bill.

  <https://example.org/ailn/graph/static>          ontology (nav.ttl), AAA codes (local file), vocabulary
  <https://example.org/ailn/graph/bill/{bill_id}>  one bill's triples (navigator.slice.graph_build.bill_graph,
                                                   the same builder build_app_graph uses)

upsert_bill(record): build the bill's triples, validate them with ontology/shapes.ttl (pyshacl, over
the bill plus the static graph), then drop and replace only that bill's named graph in one SPARQL
update (one transaction). A bill that fails validation is not written; the reason is returned and
logged.

export(): the union of all graphs -> data/graph.ttl (full, local only) and data/graph.public.ttl.gz
(codes only: taxonomy text stripped and leak-checked, as build_app_graph does), each written to a
temp file and renamed, then data/graph.version is bumped. The app (GRAPH_RELOAD=on) reloads when
that version changes.

Seeding from the batch export (data/bills/*.json) builds the same graph build_app_graph does:
    python -m navigator.pipeline.graph seed
    python -m navigator.pipeline.graph export
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pyoxigraph as ox
import yaml
from rdflib import RDF, RDFS, Graph

from navigator.slice import context, graph_build, loader, public
from navigator.slice.ontology import NAV, iri

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
BASE = "https://example.org/ailn/graph/"
STATIC = ox.NamedNode(BASE + "static")
ID_BASE = str(iri(""))  # node IRIs: https://example.org/ailn/id/<node id>
PATHS = {**context.PATHS,
         "readings_fixture": ROOT / "data" / "fixtures" / "readings.json",
         "url_checks": ROOT / "data" / "processed" / "url_checks.json",
         "store": ROOT / "data" / "graph.oxigraph",
         "graph": ROOT / "data" / "graph.ttl",
         "public_graph": ROOT / "data" / "graph.public.ttl.gz",
         "version": ROOT / "data" / "graph.version"}


def bill_graph_name(bill_id: str) -> ox.NamedNode:
    return ox.NamedNode(BASE + "bill/" + bill_id)


@dataclass
class Upsert:
    bill_id: str
    ok: bool
    triples: int = 0
    reason: str = ""


class GraphStore:
    def __init__(self, paths: dict | None = None, store: ox.Store | None = None) -> None:
        self.paths = {**PATHS, **(paths or {})}
        self.store = store if store is not None else ox.Store(str(self.paths["store"]))
        cfg = yaml.safe_load(self.paths["config"].read_text(encoding="utf-8"))
        self.jurisdictions_cfg = cfg["jurisdictions"]
        checks_path = self.paths["url_checks"]
        # Link checks come from the cache only: an unattended run never requests official pages.
        checks = json.loads(checks_path.read_text(encoding="utf-8")) if checks_path.exists() else {}
        self.ctx = graph_build.BillContext(self.paths, self.jurisdictions_cfg, checks)
        self._static: Graph | None = None
        self._shapes = Graph().parse(self.paths["ontology"] / "shapes.ttl", format="turtle")

    # Graphs ---------------------------------------------------------------------------------

    def _replace(self, name: ox.NamedNode, g: Graph) -> int:
        nt = g.serialize(format="nt")
        self.store.update(f"DROP SILENT GRAPH {name} ; INSERT DATA {{ GRAPH {name} {{ {nt} }} }}")
        return len(g)

    def load_static(self) -> int:
        self._static = graph_build.static_graph(self.paths)
        return self._replace(STATIC, self._static)

    def static(self) -> Graph:
        if self._static is None:
            self._static = self.graph(STATIC)
        return self._static

    def graph(self, name: ox.NamedNode) -> Graph:
        data = self.store.dump(format=ox.RdfFormat.N_TRIPLES, from_graph=name)
        return Graph().parse(data=data.decode("utf-8"), format="nt") if data else Graph()

    def bill_ids(self) -> list[str]:
        return sorted(str(g.value)[len(BASE) + 5:] for g in self.store.named_graphs() if str(g.value).startswith(BASE + "bill/"))

    def triple_counts(self) -> dict[str, int]:
        return {b: sum(1 for _ in self.store.quads_for_pattern(None, None, None, bill_graph_name(b))) for b in self.bill_ids()}

    def _labels(self) -> dict[str, str]:
        """bill label -> id for every bill in the store (companion links point at loaded bills)."""
        q = (f"PREFIX nav: <{NAV}> PREFIX rdfs: <{RDFS}> "
             "SELECT ?id ?label WHERE { GRAPH ?g { ?b a nav:Bill ; nav:nodeId ?id ; rdfs:label ?label } }")
        return {r["label"].value: r["id"].value for r in self.store.query(q)}

    # One bill -------------------------------------------------------------------------------

    def build(self, rec: dict) -> Graph:
        self.ctx.ids_by_label = self._labels()
        return graph_build.bill_graph(loader.validate(rec, rec["id"]), self.ctx)

    def validate(self, g: Graph) -> tuple[bool, str]:
        """SHACL over the bill, the static graph, and the graphs of bills it links to (a companion
        link names the other bill, which is only complete together with that bill's own graph)."""
        from pyshacl import validate
        data = Graph()
        data += self.static()
        data += g
        own = {str(o) for o in g.objects(None, NAV.nodeId)}
        linked = {str(x) for s, o in g.subject_objects(NAV.companionOf) for x in (s, o)}
        for node in linked:
            other = node[len(ID_BASE):]
            if other not in own and self.store.contains_named_graph(bill_graph_name(other)):
                data += self.graph(bill_graph_name(other))
        conforms, _, text = validate(data, shacl_graph=self._shapes, inference="rdfs")
        return conforms, text

    def upsert_bill(self, rec: dict) -> Upsert:
        try:
            g = self.build(rec)
        except Exception as exc:  # noqa: BLE001 - a malformed record is reported, not written
            log.warning("%s: not written, build failed: %s", rec.get("id"), exc)
            return Upsert(rec.get("id", "?"), False, reason=f"build failed: {type(exc).__name__}: {exc}")
        ok, text = self.validate(g)
        if not ok:
            reason = "SHACL: " + " | ".join(l.strip() for l in text.splitlines() if "Message:" in l)[:1000]
            log.warning("%s: not written, %s", rec["id"], reason)
            return Upsert(rec["id"], False, len(g), reason)
        return Upsert(rec["id"], True, self._replace(bill_graph_name(rec["id"]), g))

    def remove_bill(self, bill_id: str) -> None:
        self.store.update(f"DROP SILENT GRAPH {bill_graph_name(bill_id)}")

    # Export ---------------------------------------------------------------------------------

    def export(self) -> dict:
        g = self.union()
        pub = public.strip_taxonomy(g)
        taxonomy = Graph().parse(self.paths["ontology"] / "aaa_codes.ttl") if (self.paths["ontology"] / "aaa_codes.ttl").exists() else Graph()
        if leaked := public.leaks(pub, taxonomy):
            # Taxonomy text is no longer confidential (user decision 2026-11-05), and bill text can
            # legitimately contain a short code title, so a match is reported, not fatal.
            log.warning("public graph repeats %d taxonomy strings: %s", len(leaked), "; ".join(leaked)[:300])
        _atomic_write(self.paths["graph"], g.serialize(format="turtle").encode("utf-8"))
        _atomic_write(self.paths["public_graph"], gzip.compress(pub.serialize(format="turtle").encode("utf-8"), mtime=0))
        version = self.bump_version()
        return {"triples": len(g), "public_triples": len(pub), "bills": len(self.bill_ids()), "version": version}

    def union(self) -> Graph:
        """All graphs as one rdflib Graph (N-Quads dump, parsed as a dataset, then merged)."""
        from rdflib import Dataset
        ds = Dataset()
        ds.parse(data=self.store.dump(format=ox.RdfFormat.N_QUADS).decode("utf-8"), format="nquads")
        g = Graph()
        for prefix, ns in Graph().parse(self.paths["ontology"] / "nav.ttl", format="turtle").namespaces():
            g.bind(prefix, ns)
        for s, p, o, _ in ds.quads((None, None, None, None)):
            g.add((s, p, o))
        return g

    def bump_version(self) -> int:
        path = self.paths["version"]
        try:
            current = json.loads(path.read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError):
            current = 0
        new = current + 1
        _atomic_write(path, (json.dumps({"version": new, "exported_at": datetime.now(timezone.utc)
                                         .isoformat(timespec="seconds").replace("+00:00", "Z")}) + "\n").encode("utf-8"))
        return new


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)  # readers see the old file or the new one, never half of one


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The pipeline's persistent graph (data/graph.oxigraph).")
    ap.add_argument("command", choices=["seed", "export", "status"])
    ap.add_argument("--bills", type=Path, default=PATHS["bills"], help="seed: bill records (default data/bills)")
    args = ap.parse_args(argv)
    gs = GraphStore()
    if args.command == "seed":
        print(f"static graph: {gs.load_static()} triples")
        recs = loader.load_bills(args.bills)
        failed = 0
        for rec in recs:
            r = gs.upsert_bill(rec)
            if not r.ok:
                failed += 1
                print(f"  {rec['id']}: {r.reason}")
        print(f"{len(recs) - failed} of {len(recs)} bills written to {PATHS['store'].relative_to(ROOT)}")
        return 1 if failed else 0
    if args.command == "export":
        out = gs.export()
        print(f"exported {out['bills']} bills, {out['triples']} triples (public {out['public_triples']}); "
              f"graph version {out['version']}")
        return 0
    counts = gs.triple_counts()
    print(f"{len(counts)} bills, {sum(counts.values())} bill triples; static graph present: "
          f"{gs.store.contains_named_graph(STATIC)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
