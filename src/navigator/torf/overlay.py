"""TORF results -> the app's graph, at load time.

scripts/build_torf.py writes data/torf/results.json (gitignored). When the app loads and both
that file and the constants exist (and TORF isn't "off"), `load()` adds to the in-memory graph:

  provision nav:hasTonalUnit unit          unit: sentence index, span, nav:hasTonalProfile
  provision nav:hasInterpretationSet set   set: divergence D, materialDivergence M, reach R,
                                           surfaced, hasAmbiguitySource, hasInterpretation...
  interpretation                           readingText, rank, confidenceWeight, hasTonalProfile,
                                           competesWith the set's other readings

and returns the results by provision for the views below. Nothing is written to disk, so no
committed graph and no hosted build ever carries TORF values.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from rdflib import RDF, XSD, Graph, Literal

from navigator.slice.ontology import NAV, iri
from navigator.torf import constants

ROOT = Path(__file__).resolve().parents[3]
RESULTS = ROOT / "data" / "torf" / "results.json"
ZONES = {"Strongly generative": NAV.StronglyGenerative, "Mildly generative": NAV.MildlyGenerative,
         "Neutral": NAV.NeutralZone, "Mildly restrictive": NAV.MildlyRestrictive,
         "Strongly restrictive": NAV.StronglyRestrictive}
SOURCES = {"scope": NAV.ScopeAmbiguity, "lexical": NAV.LexicalAmbiguity, "threshold": NAV.ThresholdAmbiguity}
SOURCE_WORDS = {"scope": "what a word or qualifier reaches", "lexical": "how an operator reads",
                "threshold": "how much context to read in"}


def _dec(x: float) -> Literal:
    return Literal(f"{x:.4f}", datatype=XSD.decimal)


def _profile(g: Graph, node, ti: float, sat: float | None, zone: str, preliminary: bool) -> None:
    g.add((node, RDF.type, NAV.TonalProfile))
    g.add((node, NAV.tonalInference, _dec(ti)))
    if sat is not None:
        g.add((node, NAV.saturation, _dec(sat)))
    if zone in ZONES:
        g.add((node, NAV.inZone, ZONES[zone]))
    g.add((node, NAV.valuesArePreliminary, Literal(preliminary)))


def add(g: Graph, results: dict) -> int:
    """Add TORF triples for every provision in the graph that has results. Returns how many."""
    run, provs = results["run"], results["provisions"]
    known = {str(o) for o in g.objects(None, NAV.nodeId)}
    r = iri("torf/run")
    g.add((r, RDF.type, NAV.TorfRun))
    g.add((r, NAV.parserIdentity, Literal(run["parser"])))
    g.add((r, NAV.constantsVersion, Literal(run["constants_version"])))
    g.add((r, NAV.constantsHash, Literal(run["constants_hash"])))
    pre = bool(run.get("preliminary", True))
    n = 0
    for pid, res in provs.items():
        if pid not in known:
            continue
        n += 1
        prov = iri(pid)
        for s in res["sentences"]:
            u = iri(f"{pid}/torf/unit-{s['k']}")
            g.add((prov, NAV.hasTonalUnit, u))
            g.add((u, RDF.type, NAV.TonalUnit))
            g.add((u, NAV.sentenceIndex, Literal(s["k"])))
            g.add((u, NAV.producedBy, r))
            _profile(g, iri(f"{pid}/torf/unit-{s['k']}/profile"), s["ti"], s["saturation"], s["zone"], pre)
            g.add((u, NAV.hasTonalProfile, iri(f"{pid}/torf/unit-{s['k']}/profile")))
        for st in res["sets"]:
            sn = iri(f"{pid}/torf/s{st['sentence']}")
            g.add((prov, NAV.hasInterpretationSet, sn))
            g.add((sn, RDF.type, NAV.InterpretationSet))
            g.add((sn, NAV.sentenceIndex, Literal(st["sentence"])))
            g.add((sn, NAV.divergence, _dec(st["D"])))
            g.add((sn, NAV.materialDivergence, Literal(st["M"])))
            g.add((sn, NAV.reach, Literal(st["R"])))
            g.add((sn, NAV.surfaced, Literal(st["surfaced"])))
            g.add((sn, NAV.producedBy, r))
            for src in st["sources"]:
                g.add((sn, NAV.hasAmbiguitySource, SOURCES[src]))
            nodes = []
            for rd in st["readings"]:
                i = iri(f"{pid}/torf/s{st['sentence']}/{rd['label']}")
                nodes.append(i)
                g.add((sn, NAV.hasInterpretation, i))
                g.add((i, RDF.type, NAV.Interpretation))
                g.add((i, NAV.readingLabel, Literal(rd["label"])))
                g.add((i, NAV.readingText, Literal(rd["text"])))
                g.add((i, NAV.interpretationRank, Literal(rd["rank"])))
                g.add((i, NAV.confidenceWeight, _dec(rd["weight"])))
                _profile(g, iri(f"{pid}/torf/s{st['sentence']}/{rd['label']}/profile"), rd["ti"], None, rd["zone"], pre)
                g.add((i, NAV.hasTonalProfile, iri(f"{pid}/torf/s{st['sentence']}/{rd['label']}/profile")))
                for src in rd["sources"]:
                    g.add((i, NAV.hasAmbiguitySource, SOURCES[src]))
            for a in nodes:
                for b in nodes:
                    if a != b:
                        g.add((a, NAV.competesWith, b))
            if st["collapsed_to"]:
                g.add((sn, NAV.collapsedTo, iri(f"{pid}/torf/s{st['sentence']}/{st['collapsed_to']}")))
    return n


def load(g: Graph, path: Path = RESULTS) -> dict | None:
    """Add TORF results to `g` when enabled. Returns {"run", "provisions"} or None."""
    if os.environ.get("TORF", "").lower() == "off" or not path.exists() or constants.load() is None:
        return None
    results = json.loads(path.read_text(encoding="utf-8"))
    add(g, results)
    return results


def view(results: dict | None, pid: str, text: str) -> dict | None:
    """What an answer shows for one provision: a heat strip (one zone per sentence), the headline
    zone, and the interpretation sets (surfaced ones first), with the text each one is about."""
    if not results or pid not in results["provisions"]:
        return None
    r = results["provisions"][pid]
    sents = [{"k": s["k"], "zone": s["zone"], "ti": s["ti"], "saturation": s["saturation"],
              "priority": s["priority"], "context_flag": s["context_flag"], "chars": s["end"] - s["start"],
              "nodes": sorted(({"text": c["text"], "type": c["type"], "beta": c["beta"], "iota": c["iota"],
                                "value": c["value"]} for c in s["contributions"]), key=lambda c: -abs(c["value"]))[:4]}
             for s in r["sentences"]]
    sets = [{"id": f"{pid}#torf/s{st['sentence']}", "sentence": st["sentence"], "text": text[st["start"]:st["end"]],
             "about": st["about"], "sources": [SOURCE_WORDS[x] for x in st["sources"]],
             "D": st["D"], "M": st["M"], "R": st["R"], "surfaced": st["surfaced"], "pruned": st["pruned"],
             "collapsed_to": st["collapsed_to"],
             "readings": [{k: rd[k] for k in ("label", "rank", "text", "ti", "zone", "weight")} for rd in st["readings"]]}
            for st in r["sets"]]
    sets.sort(key=lambda s: (not s["surfaced"], -s["D"]))
    return {"headline": r["headline"], "sentences": sents, "sets": sets,
            "surfaced": sum(s["surfaced"] for s in sets), "preliminary": results["run"].get("preliminary", True)}
