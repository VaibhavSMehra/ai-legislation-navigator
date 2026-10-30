"""Run TORF over every provision in the app's graph. PRELIMINARY: uncalibrated constants.

Reads provision texts from the codes-only graph (data/graph.public.ttl.gz), parses each with the
Stanza constituency parser (cached in data/torf/parses.jsonl), scores it and builds interpretation
sets (navigator.torf.interpret). The web app adds the results to its graph at load time
(navigator.torf.overlay); they are never written into a committed graph.

Saturation starts from S_0 = the summed TI of the bill's findings or purposes provision when one
is loaded, else 0. Historical tuning: no reference corpus exists yet, so no tuning key is applied,
and the audit log says so.

Writes (all gitignored, local only):
  data/torf/results.json  per provision: sentences (TI, saturation, zone, contributions) and
                          interpretation sets (readings, D, M, R, surfaced)
  data/torf/audit.json    parser identity, constants and their hash, decay, analysis date, the
                          metadata available per bill and the tuning applied (Methods 2.8; patent
                          audit log)

Usage:
    python scripts/build_torf.py [--limit N]
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rdflib import RDF, RDFS, Graph  # noqa: E402

from navigator.slice.ontology import NAV  # noqa: E402
from navigator.torf import constants, interpret  # noqa: E402

OUT = ROOT / "data" / "torf"
GRAPH = ROOT / "data" / "graph.public.ttl.gz"
PREAMBLE = re.compile(r"\b(findings?|purposes?|sense of congress)\b", re.I)


def provisions(g: Graph) -> list[dict]:
    out = []
    for bill in g.subjects(RDF.type, NAV.Bill):
        for p in g.objects(bill, NAV.hasProvision):
            out.append({"id": str(g.value(p, NAV.nodeId)), "bill_id": str(g.value(bill, NAV.nodeId)),
                        "bill": str(g.value(bill, RDFS.label)), "heading": str(g.value(p, NAV.heading) or ""),
                        "text": str(g.value(p, NAV.text) or ""), "jurisdiction": str(g.value(g.value(bill, NAV.hasJurisdiction), NAV.jurisdictionCode) or ""),
                        "introduced": str(g.value(bill, NAV.introducedDate) or "")})
    return sorted(out, key=lambda p: p["id"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="only the first N provisions (test runs)")
    args = ap.parse_args()
    C = constants.load()
    if C is None:
        print("TORF constants not found (config/torf_constants.yaml) or TORF=off; nothing to do.")
        return 1
    from navigator.torf.parser import StanzaParser

    with gzip.open(GRAPH, "rt", encoding="utf-8") as f:
        g = Graph().parse(data=f.read(), format="turtle")
    provs = provisions(g)[: args.limit]
    parser = StanzaParser()
    t0 = time.perf_counter()
    parsed = dict(zip((p["id"] for p in provs), parser.parse_many([p["text"] for p in provs])))

    # S_0 per bill: the summed TI of its findings/purposes provision, when one is loaded.
    s0 = {}
    for p in provs:
        if PREAMBLE.search(p["heading"]) and parsed[p["id"]]:
            r = interpret.analyze(p["text"], parsed[p["id"]], C)
            s0[p["bill_id"]] = round(sum(s["ti"] for s in r["sentences"]), 4)
    results = {}
    for p in provs:
        r = interpret.analyze(p["text"], parsed[p["id"]], C, s0.get(p["bill_id"], 0.0))
        r["preamble_s0"] = p["bill_id"] in s0
        results[p["id"]] = r

    OUT.mkdir(parents=True, exist_ok=True)
    run = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "parser": parser.identity,
           "constants_version": C.version, "constants_hash": C.digest, "preliminary": C.preliminary,
           "decay": C.decay, "decay_is_preliminary": C.preliminary,
           "structural_ambiguity": "not detected: the parser returns one best parse",
           "historical_tuning": "none applied: no reference corpus yet (neutral baseline)", "provisions": len(results)}
    (OUT / "results.json").write_text(json.dumps({"run": run, "provisions": results}, ensure_ascii=False),
                                      encoding="utf-8")
    audit = {**run, "constants": C.raw, "source": C.source,
             "metadata": {p["bill_id"]: {"jurisdiction": p["jurisdiction"], "introduced": p["introduced"],
                                         "tuning_key": None, "s0_from_preamble": p["bill_id"] in s0}
                          for p in provs}}
    (OUT / "audit.json").write_text(json.dumps(audit, indent=1, ensure_ascii=False, default=str), encoding="utf-8")

    sets = [s for r in results.values() for s in r["sets"]]
    zones = Counter(s["zone"] for r in results.values() for s in r["sentences"])
    print(f"\n*** PRELIMINARY, UNCALIBRATED ***  {len(results)} provisions, "
          f"{sum(len(r['sentences']) for r in results.values())} sentences, {time.perf_counter() - t0:.0f}s")
    print(f"Sentence zones: {dict(zones)}")
    print(f"Interpretation sets: {len(sets)}; surfaced for a person: {sum(s['surfaced'] for s in sets)} "
          f"(M=1: {sum(s['M'] for s in sets)}); sources {dict(Counter(x for s in sets for x in s['sources']))}")
    print(f"Provisions with a surfaced set: {sum(any(s['surfaced'] for s in r['sets']) for r in results.values())}")
    print(f"Wrote {(OUT / 'results.json').relative_to(ROOT)} and {(OUT / 'audit.json').relative_to(ROOT)} (local only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
