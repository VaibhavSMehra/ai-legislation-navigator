"""Codes-only copy of the graph for hosted builds.

The AAA taxonomy is confidential: a hosted build may show bare codes ("H05") but no titles,
definitions, include/boundary notes, or anything else from the codebook. `strip_taxonomy` keeps
only the structure of each code node (type, notation, broader/narrower, scheme membership) and
drops every other triple about it. It also drops nav:claimedQuote: a model quote that wasn't
found in the bill text, which in practice can be taxonomy wording the model echoed back.
`leaks` checks a graph against the full taxonomy file, so
the build fails instead of publishing text it shouldn't.
"""

from __future__ import annotations

from rdflib import OWL, RDF, SKOS, Graph, Literal

from navigator.slice.ontology import NAV

KEEP = {RDF.type, SKOS.notation, SKOS.broader, SKOS.narrower, SKOS.inScheme, SKOS.topConceptOf,
        SKOS.hasTopConcept, OWL.versionInfo}
CODE_CLASSES = {NAV.AAACode, NAV.Cluster, NAV.Topic, NAV.OtherCode, NAV.WatchlistTheme}
DROP = {NAV.claimedQuote}
MIN_LEAK_LEN = 12  # shorter literals ("H05", "Topic") are codes or generic words, not taxonomy text


def taxonomy_nodes(g: Graph) -> set:
    nodes = {s for c in CODE_CLASSES for s in g.subjects(RDF.type, c)}
    nodes |= {o for s in nodes for o in g.objects(s, SKOS.inScheme)}
    return nodes


def strip_taxonomy(g: Graph) -> Graph:
    """A copy of `g` without taxonomy text (titles, definitions, notes)."""
    nodes = taxonomy_nodes(g)
    out = Graph()
    for prefix, ns in g.namespaces():
        out.bind(prefix, ns)
    for s, p, o in g:
        if (s in nodes and p not in KEEP) or p in DROP:
            continue
        out.add((s, p, o))
    return out


def leaks(public: Graph, taxonomy: Graph) -> list[str]:
    """Taxonomy literals (titles, definitions) that appear anywhere in `public`'s literals."""
    return text_leaks("\n".join(str(o) for o in public.objects() if isinstance(o, Literal)), taxonomy)


def text_leaks(blob: str, taxonomy: Graph) -> list[str]:
    """Taxonomy literals (titles, definitions) that appear in `blob`, e.g. exported JSON."""
    secret = {str(o) for s, p, o in taxonomy if isinstance(o, Literal) and p not in KEEP
              and len(str(o)) >= MIN_LEAK_LEN}
    return sorted(t for t in secret if t in blob)
