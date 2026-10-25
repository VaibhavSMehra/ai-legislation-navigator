"""Build the generated ontology files.

  ontology/aaa_codes.ttl  AAA's codes as SKOS, from data/codebook.txt. CONFIDENTIAL (contains
                          definitions): gitignored, regenerate locally.
  ontology/vocab.ttl      the search vocabulary as SKOS, from data/vocabulary.md. Relation to
                          "artificial intelligence" becomes skos:broader / skos:narrower /
                          skos:related; "Same as" terms become skos:altLabel of the anchor (and
                          skos:exactMatch); the signal is nav:signal.

Both carry owl:versionInfo so a change shows up in tests.
"""

from __future__ import annotations

import re
from pathlib import Path

from rdflib import RDF, RDFS, SKOS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL

from navigator.slice.matcher import parse_vocabulary_md, slug

NAV = Namespace("https://example.org/ailn/nav#")
AAA = Namespace("https://example.org/ailn/aaa/")
VOCAB = Namespace("https://example.org/ailn/vocab/")
ANCHOR = VOCAB["artificial-intelligence"]
AAA_VERSION = "aaa-codes 0.1.0"
VOCAB_VERSION = "vocab 0.1.0"


def _graph() -> Graph:
    g = Graph()
    for p, ns in (("nav", NAV), ("aaa", AAA), ("vocab", VOCAB), ("skos", SKOS), ("owl", OWL)):
        g.bind(p, ns)
    return g


def parse_codebook(text: str) -> dict:
    """Parse data/codebook.txt (written by slice_prep.py codebook) into entries."""
    entries, cur = [], None
    for line in text.splitlines():
        if m := re.match(r"^(CLUSTER|TOPIC|OTHER|WATCHLIST) (\S+) \| (.+)$", line):
            cur = {"kind": m.group(1), "code": m.group(2), "title": m.group(3), "fields": {}}
            entries.append(cur)
        elif cur and (m := re.match(r"^\s+(Definition|Includes|Boundary|Promotion trigger|Related): (.*)$", line)):
            cur["fields"][m.group(1)] = m.group(2)
        elif cur and line.startswith("  ") and line.strip():
            cur["fields"]["Description"] = line.strip()
    version = re.search(r"version (\S+?)\.", text)
    return {"version": version.group(1) if version else "", "entries": entries}


def build_aaa_codes(codebook: Path) -> Graph:
    cb = parse_codebook(codebook.read_text(encoding="utf-8"))
    g = _graph()
    scheme = AAA["scheme"]
    g.add((scheme, RDF.type, SKOS.ConceptScheme))
    g.add((scheme, RDFS.label, Literal("AAA AI Legislation Taxonomy")))
    g.add((scheme, OWL.versionInfo, Literal(f"{AAA_VERSION} (taxonomy {cb['version']})")))
    for e in cb["entries"]:
        c = AAA[e["code"]]
        g.add((c, RDF.type, SKOS.Concept))
        g.add((c, RDF.type, NAV.AAACode))
        g.add((c, SKOS.inScheme, scheme))
        g.add((c, SKOS.notation, Literal(e["code"])))
        g.add((c, SKOS.prefLabel, Literal(e["title"], lang="en")))
        f = e["fields"]
        if e["kind"] == "CLUSTER":
            g.add((c, SKOS.topConceptOf, scheme))
            g.add((c, SKOS.definition, Literal(f.get("Description", ""), lang="en")))
            g.add((c, RDF.type, NAV.Cluster))
        else:
            if e["kind"] in ("TOPIC", "OTHER"):
                g.add((c, SKOS.broader, AAA[e["code"][0]]))
            g.add((c, RDF.type, {"TOPIC": NAV.Topic, "OTHER": NAV.OtherCode, "WATCHLIST": NAV.WatchlistTheme}[e["kind"]]))
            if f.get("Definition"):
                g.add((c, SKOS.definition, Literal(f["Definition"], lang="en")))
            if f.get("Includes"):
                g.add((c, NAV.includes, Literal(f["Includes"], lang="en")))
            if f.get("Boundary"):
                g.add((c, NAV.boundary, Literal(f["Boundary"], lang="en")))
            if f.get("Promotion trigger"):
                g.add((c, NAV.promotionTrigger, Literal(f["Promotion trigger"], lang="en")))
    return g


def build_vocab(vocabulary_md: Path) -> Graph:
    g = _graph()
    scheme = VOCAB["scheme"]
    g.add((scheme, RDF.type, SKOS.ConceptScheme))
    g.add((scheme, RDFS.label, Literal("AI search vocabulary")))
    g.add((scheme, OWL.versionInfo, Literal(VOCAB_VERSION)))
    g.add((ANCHOR, RDF.type, SKOS.Concept))
    g.add((ANCHOR, SKOS.inScheme, scheme))
    g.add((ANCHOR, SKOS.topConceptOf, scheme))
    g.add((ANCHOR, SKOS.prefLabel, Literal("artificial intelligence", lang="en")))
    for c in parse_vocabulary_md(vocabulary_md):
        node = VOCAB[c.id.split(":", 1)[1]]
        if node == ANCHOR:
            g.add((ANCHOR, NAV.signal, Literal(c.signal)))
            continue
        g.add((node, RDF.type, SKOS.Concept))
        g.add((node, SKOS.inScheme, scheme))
        g.add((node, SKOS.prefLabel, Literal(c.label, lang="en")))
        for v in c.variants[1:]:
            g.add((node, SKOS.altLabel, Literal(v, lang="en")))
        g.add((node, NAV.signal, Literal(c.signal)))
        g.add((node, NAV.vocabSection, Literal(c.section)))
        rel = {"Narrower": (node, SKOS.broader, ANCHOR), "Broader": (ANCHOR, SKOS.broader, node),
               "Related": (node, SKOS.related, ANCHOR)}.get(c.relation)
        if rel:
            g.add(rel)
        elif c.relation == "Same as":
            g.add((node, SKOS.exactMatch, ANCHOR))
            for v in c.variants:
                g.add((ANCHOR, SKOS.altLabel, Literal(v, lang="en")))
    _add_tables(g, vocabulary_md)
    return g


def _add_tables(g: Graph, vocabulary_md: Path) -> None:
    """False-positive rules (section 9) and arbitration impact terms (section 10)."""
    section, header = 0, []
    for line in vocabulary_md.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"^## (\d+)\.", line):
            section, header = int(m.group(1)), []
            continue
        if section not in (9, 10) or not line.startswith("|") or set(line) <= {"|", "-"}:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not header:
            header = cells
            continue
        row = dict(zip(header, cells))
        if section == 9:
            n = VOCAB[f"fp-{slug(row['Word or pattern'])}"]
            g.add((n, RDF.type, NAV.FalsePositiveRule))
            g.add((n, RDFS.label, Literal(row["Word or pattern"])))
            g.add((n, NAV.usualMeaning, Literal(row["Usual non-AI meaning"])))
            g.add((n, NAV.rule, Literal(row["Rule"])))
        else:
            n = VOCAB[f"arb-{slug(row['Term'])[:60]}"]
            g.add((n, RDF.type, NAV.ArbitrationImpactTerm))
            g.add((n, SKOS.prefLabel, Literal(row["Term"], lang="en")))
            g.add((n, NAV.impactGroup, Literal(row["Group"])))
            g.add((n, NAV.arbitrationImpact, Literal(row["Impact"])))
            g.add((n, NAV.whyItMatters, Literal(row["Why it matters"])))
            for code in re.findall(r"\b[A-K]\d{2}\b|\bW\d{2}\b", row.get("AAA code area", "")):
                g.add((n, NAV.signalsCode, AAA[code]))


def write(g: Graph, path: Path, header: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + g.serialize(format="turtle"), encoding="utf-8", newline="\n")


def version_of(path: Path) -> str:
    """owl:versionInfo of an ontology file (for tests and the UI footer)."""
    g = Graph().parse(path)
    return next((str(o) for o in g.objects(None, OWL.versionInfo)), "")


def iri(node_id: str) -> URIRef:
    """IRI for a stable node ID such as us-fed/119/hr/9715/sec-2."""
    return URIRef(f"https://example.org/ailn/id/{node_id}")
