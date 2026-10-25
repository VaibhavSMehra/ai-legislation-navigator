"""SPARQL templates: lookup, comparison, trend, impact terms. Standard SPARQL 1.1 only.

Parameters are written into VALUES blocks (no rdflib-specific initBindings), so the same text
runs on any triple store. Subjects expand with property paths: a cluster reaches its topics via
skos:broader*, and a vocabulary concept reaches narrower terms via skos:broader*. Jurisdiction
is always a parameter; nothing here names a jurisdiction.
"""

from __future__ import annotations

import pandas as pd
from rdflib import Graph, URIRef

from navigator.slice.ontology import AAA, VOCAB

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


LOOKUP = PREFIXES + """
SELECT ?billId ?billLabel ?title ?jurCode ?provId ?section ?heading ?matchedBy ?code ?concept ?status
       ?confidence ?quote ?start ?end ?onBoundary ?introduced ?url
WHERE {
  {{JURISDICTIONS}}
  {{STATUSES}}
  ?bill a nav:Bill ; nav:nodeId ?billId ; rdfs:label ?billLabel ; nav:title ?title ;
        nav:hasJurisdiction ?jur ; nav:hasProvision ?prov ; nav:sourceURL ?url .
  ?jur nav:jurisdictionCode ?jurCode .
  ?prov nav:nodeId ?provId ; nav:sectionLabel ?section ; nav:heading ?heading ; nav:onBoundary ?onBoundary .
  {
    {{TOPICS}}
    ?prov nav:assignment ?a .
    ?a nav:topic ?code ; nav:status ?status ; nav:confidence ?confidence ; nav:sourceSpan ?span .
    ?code skos:broader* ?subjectTopic .
    BIND("topic" AS ?matchedBy)
  } UNION {
    {{CONCEPTS}}
    ?prov nav:hasConceptMention ?cm .
    ?cm nav:concept ?concept ; nav:sourceSpan ?span .
    ?concept skos:broader* ?subjectConcept .
    BIND("concept" AS ?matchedBy) BIND("accepted" AS ?status) BIND("" AS ?confidence)
  } UNION {
    {{IMPACT}}
    ?prov nav:hasImpactMention ?im .
    ?im nav:impactTerm ?concept ; nav:sourceSpan ?span .
    BIND("impact" AS ?matchedBy) BIND("accepted" AS ?status) BIND("" AS ?confidence)
  }
  ?span nav:startOffset ?start ; nav:endOffset ?end ; nav:quote ?quote .
  OPTIONAL { ?bill nav:introducedDate ?introduced }
}
ORDER BY ?billLabel ?section ?code
"""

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


def _frame(g: Graph, q: str) -> pd.DataFrame:
    res = g.query(q)
    cols = [str(v) for v in res.vars]
    return pd.DataFrame([[None if x is None else x.toPython() for x in row] for row in res], columns=cols)


def lookup(g: Graph, jurisdictions, topics=(), concepts=(), impact_terms=(), include_pending: bool = True) -> pd.DataFrame:
    statuses = ["accepted", "pending_review"] if include_pending else ["accepted"]
    q = render(LOOKUP,
               JURISDICTIONS=_values("jurCode", jurisdictions, "lit"),
               STATUSES=_values("status", statuses, "lit"),
               TOPICS=_values("subjectTopic", topic_iris(topics), "iri"),
               CONCEPTS=_values("subjectConcept", concept_iris(concepts), "iri"),
               IMPACT=_values("concept", [URIRef(t) for t in impact_terms] or [URIRef(NONE)], "iri"))
    return _frame(g, q)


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
