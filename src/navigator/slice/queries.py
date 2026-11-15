"""SPARQL templates: lookup, comparison, trend, impact terms. Standard SPARQL 1.1 only.

Parameters are written into VALUES blocks (no rdflib-specific initBindings), so the same text
runs on any triple store. Subjects expand with property paths: a cluster reaches its topics via
skos:broader*, and a vocabulary concept reaches narrower terms via skos:broader*. Jurisdiction
is always a parameter; nothing here names a jurisdiction.
"""

from __future__ import annotations

import gzip
import logging
import time
import os
import weakref
from pathlib import Path

import pandas as pd
from rdflib import BNode, Graph, Literal, URIRef

from navigator.slice.ontology import AAA, VOCAB

log = logging.getLogger(__name__)

PREFIXES = """PREFIX nav:  <https://example.org/ailn/nav#>
PREFIX aaa:  <https://example.org/ailn/aaa/>
PREFIX vocab: <https://example.org/ailn/vocab/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
"""


def _lit(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _values(var: str, items, kind: str) -> str:
    if kind == "iri":
        vals = " ".join(f"<{i}>" for i in items)
    else:
        vals = " ".join(_lit(i) for i in items)
    return f"VALUES ?{var} {{ {vals} }}"


# Lookup runs one query per matching route (topic, concept, impact term) and per subject, with the
# subject passed as an initial binding. rdflib evaluates VALUES blocks and UNIONs as joins after
# the patterns run unconstrained (tens of seconds on this graph); a bound subject at the head of
# a single pattern list is evaluated outward from it in milliseconds. Jurisdiction and status are
# filtered in pandas afterwards.
_LOOKUP_TAIL = """
  ?bill nav:hasProvision ?prov .
  ?bill nav:nodeId ?billId ; rdfs:label ?billLabel ; nav:title ?title ; nav:sourceURL ?url ;
        nav:hasJurisdiction ?jur .
  ?jur nav:jurisdictionCode ?jurCode .
  ?prov nav:nodeId ?provId ; nav:sectionLabel ?section ; nav:heading ?heading ; nav:onBoundary ?onBoundary .
  ?span nav:startOffset ?start ; nav:endOffset ?end ; nav:quote ?quote .
}"""
_LOOKUP_VARS = ("?billId ?billLabel ?title ?jurCode ?provId ?section ?heading ?code ?concept ?status ?confidence "
                "?quote ?start ?end ?onBoundary ?url")

LOOKUP_TOPIC = PREFIXES + "SELECT " + _LOOKUP_VARS + """ WHERE {
  ?code skos:broader* ?subject .
  ?a nav:topic ?code .
  ?a nav:status ?status ; nav:confidence ?confidence ; nav:sourceSpan ?span .
  ?prov nav:assignment ?a .""" + _LOOKUP_TAIL

LOOKUP_CONCEPT = PREFIXES + "SELECT " + _LOOKUP_VARS + """ WHERE {
  ?concept skos:broader* ?subject .
  ?cm nav:concept ?concept .
  ?cm nav:sourceSpan ?span .
  ?prov nav:hasConceptMention ?cm .""" + _LOOKUP_TAIL

LOOKUP_IMPACT = PREFIXES + "SELECT " + _LOOKUP_VARS + """ WHERE {
  ?im nav:impactTerm ?subject .
  ?im nav:sourceSpan ?span .
  ?prov nav:hasImpactMention ?im .
  BIND(?subject AS ?concept)""" + _LOOKUP_TAIL

LOOKUP_COLUMNS = ["billId", "billLabel", "title", "jurCode", "provId", "section", "heading", "matchedBy", "code",
                  "concept", "status", "confidence", "quote", "start", "end", "onBoundary", "url"]

COMPARISON = PREFIXES + """
SELECT ?billId ?billLabel ?title ?headline ?provId ?kind ?value ?status
WHERE {
  {{BILLS}}
  ?bill nav:nodeId ?billId ; rdfs:label ?billLabel ; nav:title ?title ; nav:hasProvision ?prov .
  ?prov nav:nodeId ?provId .
  OPTIONAL { ?bill nav:headlineTopic ?headline }
  {
    ?prov nav:assignment ?a . ?a nav:topic ?value ; nav:status ?status .
    FILTER(?status != "rejected") BIND("topic" AS ?kind)
  } UNION {
    ?prov nav:hasDeonticTag ?d . ?d nav:deonticForce ?value . BIND("deontic" AS ?kind) BIND("" AS ?status)
  } UNION {
    ?prov nav:hasActor ?ac . ?ac rdfs:label ?value . BIND("actor" AS ?kind) BIND("" AS ?status)
  }
}
"""

TREND = PREFIXES + """
SELECT ?month (COUNT(DISTINCT ?bill) AS ?bills) (GROUP_CONCAT(DISTINCT ?billId; separator=" ") AS ?billIds)
       (GROUP_CONCAT(DISTINCT CONCAT(?billId, "|", ?provId); separator=" ") AS ?provIds)
WHERE {
  {{JURISDICTIONS}}
  {{SESSIONS}}
  {{STATUSES}}
  {{TOPICS}}
  ?bill a nav:Bill ; nav:nodeId ?billId ; nav:hasJurisdiction ?jur ; nav:session ?session ;
        nav:introducedMonth ?month ; nav:hasProvision ?prov .
  ?jur nav:jurisdictionCode ?jurCode .
  ?prov nav:nodeId ?provId ; nav:assignment ?a . ?a nav:topic ?code ; nav:status ?status .
  ?code skos:broader* ?subjectTopic .
}
GROUP BY ?month
ORDER BY ?month
"""

# Arbitration impact terms to search: all of them when the question is about arbitration, else
# the terms whose AAA code area falls under a subject code (a cluster reaches its topics).
IMPACT_TERMS = PREFIXES + """
SELECT DISTINCT ?term ?label ?group ?impact ?why
WHERE {
  ?term a nav:ArbitrationImpactTerm ; skos:prefLabel ?label ; nav:impactGroup ?group ;
        nav:arbitrationImpact ?impact ; nav:whyItMatters ?why .
  {
    {{ALL}}
    FILTER(?all)
  } UNION {
    {{TOPICS}}
    ?term nav:signalsCode ?code .
    ?code skos:broader* ?subjectTopic .
  }
}
ORDER BY ?impact ?label
"""

NONE = "urn:ailn:none"  # VALUES with a dummy IRI when a subject list is empty (matches nothing)


def render(template: str, **blocks: str) -> str:
    out = template
    for k, v in blocks.items():
        out = out.replace("{{" + k + "}}", v)
    return out


def topic_iris(codes) -> list[URIRef]:
    return [AAA[c] for c in codes] or [URIRef(NONE)]


def concept_iris(ids) -> list[URIRef]:
    return [VOCAB[c.split(":", 1)[-1]] for c in ids] or [URIRef(NONE)]


# A graph can have a pyoxigraph copy to run these queries on. rdflib's in-memory SPARQL evaluates
# the joins row by row: a lookup returning ~10,000 rows takes minutes on the graph with state bills,
# and oxigraph takes under a second. Same query text, same results. QUERY_ENGINE=rdflib turns it off.
_STORES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def use_store(g: Graph, path: Path) -> None:
    """Load the Turtle file `g` was parsed from (.ttl or .ttl.gz) into an in-memory pyoxigraph store
    and run this module's queries for `g` there. The copy must hold the triples these queries read;
    review decisions add only decision nodes, which they don't."""
    import pyoxigraph as ox
    data = gzip.open(path, "rb").read() if path.suffix == ".gz" else path.read_bytes()
    store = ox.Store()
    store.bulk_load(input=data, format=ox.RdfFormat.TURTLE)
    _STORES[g] = store


def relabel(g: Graph, changes) -> None:
    """Replace rdfs:label values in `g` and in its query copy: changes = [(subject, old, new)]."""
    from rdflib.namespace import RDFS
    for s, old, new in changes:
        g.set((s, RDFS.label, new))
    store = _STORES.get(g)
    if store is not None and changes:
        lab = RDFS.label.n3()
        store.update("DELETE DATA { " + " ".join(f"{s.n3()} {lab} {o.n3()} ." for s, o, _ in changes) + " } ; "
                     "INSERT DATA { " + " ".join(f"{s.n3()} {lab} {n.n3()} ." for s, _, n in changes) + " }")


def _store_for(g: Graph):
    return None if os.environ.get("QUERY_ENGINE", "").lower() == "rdflib" else _STORES.get(g)


def _py(t):
    """A pyoxigraph term as the Python value rdflib's toPython() gives for the same term."""
    import pyoxigraph as ox
    if t is None:
        return None
    if isinstance(t, ox.NamedNode):
        return URIRef(t.value).toPython()
    if isinstance(t, ox.BlankNode):
        return BNode(t.value).toPython()
    if t.language:
        return Literal(t.value, lang=t.language).toPython()
    # Fast paths for the common types (building an rdflib Literal per cell made a 50,000-row lookup
    # take ~30 s); the results are the same values toPython() gives.
    dt = t.datatype.value
    if dt == _XSD_STRING:
        return t.value
    if dt == _XSD_INTEGER:
        return int(t.value)
    if dt == _XSD_BOOLEAN:
        return t.value in ("true", "1")
    return Literal(t.value, datatype=URIRef(dt)).toPython()


_XSD = "http://www.w3.org/2001/XMLSchema#"
_XSD_STRING, _XSD_INTEGER, _XSD_BOOLEAN = _XSD + "string", _XSD + "integer", _XSD + "boolean"


def _ox_frame(store, q: str, bindings: dict) -> pd.DataFrame:
    for var, val in bindings.items():  # an initial binding becomes a VALUES block at the head of WHERE
        q = q.replace("WHERE {", f"WHERE {{ VALUES ?{var} {{ {val.n3()} }}", 1)
    res = store.query(q)
    cols = [v.value for v in res.variables]
    return pd.DataFrame([[_py(sol[c]) for c in cols] for sol in res], columns=cols)


def _frame(g: Graph, q: str, bindings: dict | None = None) -> pd.DataFrame:
    store = _store_for(g)
    if store is not None:
        return _ox_frame(store, q, bindings or {})
    res = g.query(q, initBindings=bindings or {})
    cols = [str(v) for v in res.vars]
    return pd.DataFrame([[None if x is None else x.toPython() for x in row] for row in res], columns=cols)


def mention_rows(g: Graph, kind: str, subjects) -> pd.DataFrame:
    """LOOKUP_IMPACT's or LOOKUP_CONCEPT's rows, read from the graph's triple indexes. The SPARQL
    versions took ~20 s (30 impact terms) and ~10 s (one common concept, 9,000 rows) on the 50-state
    graph, since both engines start from the wrong end; this walks outward from each term's mentions,
    so it's proportional to the rows returned. kind: "impact" or "concept" (narrower concepts too)."""
    from navigator.slice.ontology import NAV
    from rdflib.namespace import RDFS, SKOS

    def v(s, p):
        return g.value(s, p)

    if kind == "impact":
        term_p, mention_p = NAV.impactTerm, NAV.hasImpactMention
        pairs = [(t, t) for t in subjects]  # (term matched, value of the concept column)
    else:
        term_p, mention_p = NAV.concept, NAV.hasConceptMention
        pairs = [(c, c) for s in subjects for c in dict.fromkeys([s, *g.transitive_subjects(SKOS.broader, s)])]
    rows = []
    for term, concept in pairs:
        for m in g.subjects(term_p, term):
            # one row per span, provision and bill, as the SPARQL join gives
            for span in g.objects(m, NAV.sourceSpan):
                for prov in g.subjects(mention_p, m):
                    for bill in g.subjects(NAV.hasProvision, prov):
                        jur = v(bill, NAV.hasJurisdiction)
                        vals = [v(bill, NAV.nodeId), v(bill, RDFS.label), v(bill, NAV.title),
                                v(jur, NAV.jurisdictionCode) if jur is not None else None,
                                v(prov, NAV.nodeId), v(prov, NAV.sectionLabel), v(prov, NAV.heading),
                                None, concept, None, None,
                                v(span, NAV.quote), v(span, NAV.startOffset), v(span, NAV.endOffset),
                                v(prov, NAV.onBoundary), v(bill, NAV.sourceURL)]
                        if any(x is None for k, x in enumerate(vals) if k not in (7, 9, 10)):
                            continue  # the SPARQL patterns are all required
                        rows.append([None if x is None else x.toPython() for x in vals])
    return pd.DataFrame(rows, columns=[c for c in LOOKUP_COLUMNS if c != "matchedBy"])


def lookup(g: Graph, jurisdictions, topics=(), concepts=(), impact_terms=(), include_pending: bool = True) -> pd.DataFrame:
    """Provisions matching any subject: topic codes (and their narrower codes), vocabulary concepts
    (and narrower), arbitration impact terms. One row per match, with its source span."""
    frames = []
    routes = [("topic", LOOKUP_TOPIC, [AAA[c] for c in topics]),
              ("concept", LOOKUP_CONCEPT, [VOCAB[c.split(":", 1)[-1]] for c in concepts]),
              ("impact", LOOKUP_IMPACT, [URIRef(t) for t in impact_terms])]
    store = _store_for(g)
    t0 = time.perf_counter()
    for matched_by, template, subjects in routes:
        if matched_by in ("impact", "concept") and subjects:
            batches = [mention_rows(g, matched_by, subjects)]
        elif store is not None and len(subjects) > 1:
            # One query for all subjects (a VALUES block): an arbitration question has ~100 impact
            # terms, and one query each took ~30 s.
            values = "VALUES ?subject { " + " ".join(s.n3() for s in subjects) + " }"
            batches = [_ox_frame(store, template.replace("WHERE {", f"WHERE {{ {values}", 1), {})]
        else:
            batches = [_frame(g, template, {"subject": s}) for s in subjects]
        log.info("lookup %s: %d subjects, %d rows, %.1fs", matched_by, len(subjects), sum(len(d) for d in batches),
                 time.perf_counter() - t0)
        t0 = time.perf_counter()
        for df in batches:
            if not df.empty:
                frames.append(df.assign(matchedBy=matched_by))
    if not frames:
        return pd.DataFrame(columns=LOOKUP_COLUMNS)
    df = pd.concat(frames, ignore_index=True)
    if "status" in df and df.status.isna().any():  # concept and impact matches are vocabulary hits
        df["status"] = df.status.fillna("accepted")
    df["confidence"] = df.confidence.fillna("") if "confidence" in df else ""
    statuses = {"accepted", "pending_review"} if include_pending else {"accepted"}
    df = df[df.jurCode.isin(list(jurisdictions)) & df.status.isin(statuses)]
    # Two spans can start at the same offset (a term inside a longer match): keep the shorter, so the
    # choice doesn't depend on the order the store returns rows in.
    df = df.sort_values(["provId", "matchedBy", "start", "end", "quote"], na_position="last", kind="stable")
    df = df.drop_duplicates(["provId", "matchedBy", "code", "concept", "start"])
    return df[LOOKUP_COLUMNS].sort_values(["billLabel", "section", "code"], na_position="last").reset_index(drop=True)

def impact_terms(g: Graph, topics=(), all_terms: bool = False) -> pd.DataFrame:
    q = render(IMPACT_TERMS, ALL=f"VALUES ?all {{ {'true' if all_terms else 'false'} }}",
               TOPICS=_values("subjectTopic", topic_iris(topics), "iri"))
    return _frame(g, q)


def comparison(g: Graph, bill_ids) -> pd.DataFrame:
    from navigator.slice.ontology import iri
    return _frame(g, render(COMPARISON, BILLS=_values("bill", [iri(b) for b in bill_ids], "iri")))


def trend(g: Graph, jurisdictions, sessions, topics, include_pending: bool = True) -> pd.DataFrame:
    statuses = ["accepted", "pending_review"] if include_pending else ["accepted"]
    q = render(TREND,
               JURISDICTIONS=_values("jurCode", jurisdictions, "lit"),
               SESSIONS=_values("session", sessions, "lit"),
               STATUSES=_values("status", statuses, "lit"),
               TOPICS=_values("subjectTopic", topic_iris(topics), "iri"))
    return _frame(g, q)
