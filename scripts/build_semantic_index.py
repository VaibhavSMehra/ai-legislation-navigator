"""Build the semantic indexes once: topics (labels, synonyms, definitions) and sections (chunks of
section text), with the local sentence-transformers model. Output in data/semantic/ (gitignored).

    python scripts/build_semantic_index.py               # build both indexes
    python scripts/build_semantic_index.py --calibrate   # print top topics and hits for probe questions

The model is downloaded to data/models/ on first use; after that everything runs offline. The
console shows codes and scores only (never topic titles, definitions or labels). Thresholds live
in data/semantic/meta.json and are kept across rebuilds; set them from the --calibrate output.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from navigator.slice import semantic as S  # noqa: E402

PROBES = [  # question subject words (as the router extracts them) -> expectation for the reviewer
    "data privacy", "hiring", "arbitration", "deepfake", "chatbot child safety", "facial recognition police",
    "election misinformation", "copyright training data", "autonomous weapon", "health care insurance claim",
    "whistleblower", "critical infrastructure security", "housing tenant screening", "credit lending",
    "government procurement", "watermark synthetic content", "children online", "energy data center",
    "export control chip", "pizza recipe",
]


def sections_from_graph(path: Path) -> list[tuple[str, str, str]]:
    from rdflib import RDF

    from app import service
    from navigator.slice.ontology import NAV
    g = service._parse(path)
    out = [(str(g.value(p, NAV.nodeId)), str(g.value(p, NAV.heading) or ""), str(g.value(p, NAV.text) or ""))
           for p in g.subjects(RDF.type, NAV.Provision)]
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--graph", type=Path, default=None, help="graph file (default: the app's GRAPH_PATH logic)")
    ap.add_argument("--calibrate", action="store_true")
    args = ap.parse_args()
    from app import service
    graph = args.graph or service.graph_path()
    emb = S.Embedder()
    S.INDEX_DIR = S.default_index_dir()  # SEMANTIC_DIR, if set, picks another output directory
    S.INDEX_DIR.mkdir(parents=True, exist_ok=True)
    meta_path = S.INDEX_DIR / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    if args.calibrate:
        return calibrate(graph, emb)

    t0 = time.perf_counter()
    secs = sections_from_graph(graph)
    index = S.SectionIndex.build(secs, emb)
    index.save(S.INDEX_DIR / "sections.npz")
    print(f"sections: {len(secs)} sections, {len(index.chunk_owner)} chunks ({time.perf_counter() - t0:.0f}s)")

    tax_path, lab_path = ROOT / "config" / "taxonomy.yaml", ROOT / "config" / "topic_labels.yaml"
    n_topics = 0
    if tax_path.exists():
        tax = yaml.safe_load(tax_path.read_text(encoding="utf-8"))
        labels = (yaml.safe_load(lab_path.read_text(encoding="utf-8")) or {}).get("labels", {}) if lab_path.exists() else {}
        topics = S.TopicIndex.build(tax, labels, emb)
        topics.save(S.INDEX_DIR / "topics.npz")
        n_topics = len(set(topics.codes))
        print(f"topics: {n_topics} codes, {len(topics.codes)} texts ({sum(1 for c in tax['topics'] if c['code'] in labels)}"
              f" topics with plain-language labels)")
    else:
        print("topics: skipped (config/taxonomy.yaml not present)")

    meta.update(model=emb.name, graph=graph.name, sections=len(secs), chunks=int(len(index.chunk_owner)),
                topics=n_topics, built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                thresholds=meta.get("thresholds") or S.Thresholds().__dict__)
    S.INDEX_DIR.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {S.INDEX_DIR.relative_to(ROOT)} (gitignored); thresholds {meta['thresholds']}")
    return 0


def calibrate(graph: Path, emb) -> int:
    from app import service
    state = service.load(graph)
    sem = state.semantic
    if sem is None:
        print("build the indexes first")
        return 1
    print(f"{'subject':<32} {'top topics (code score)':<40} {'hits':>4} {'best dense':>10} {'best bm25':>9}")
    for q in PROBES:
        top = sem.topics_for(q)
        raw = sem.sections.search(q, sem.qvecs(q), 12)
        kept = sem.search(q)
        print(f"{q:<32} {' '.join(f'{c} {s:.2f}' for c, s in top):<40} {len(kept):>4} "
              f"{max((h.dense for h in raw), default=0):>10.2f} {max((h.bm25 for h in raw), default=0):>9.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
