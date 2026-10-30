"""Build and test the AI Legislation Navigator knowledge graph.

1. Load the knowledge graph model, the ghost AI language model, AAA's codes,
   the records and the test sentences.
2. Run the ghost AI matcher: check each provision against the named-AI
   vocabulary and the functional patterns, and write the match records.
3. Run the OWL 2 RL reasoner, then write review findings (possible overlap).
4. Validate with SHACL.
5. Run the named SPARQL queries.
6. Check every expected result; exit non-zero if any fails.

Usage: python3 tools/build.py   (from the model folder)
Writes build/navigator-graph.ttl and build/test-report.md
"""
import os
import re
import sys
import datetime as dt

import owlrl
from pyshacl import validate
from rdflib import BNode, Graph, Literal, Namespace, RDF, RDFS, URIRef

NAV = Namespace("https://navigator.example.org/ont/core#")
GHOST = Namespace("https://navigator.example.org/ont/ghost-ai#")
REC = Namespace("https://navigator.example.org/record/")
TEST = Namespace("https://navigator.example.org/test/")

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = ["core.ttl", "ghost-ai.ttl", "ghost-ai-patterns.ttl", "aaa-codes.ttl",
           "records.ttl", "test-fixtures.ttl"]


def load():
    g = Graph()
    for f in SOURCES:
        g.parse(os.path.join(HERE, f), format="turtle")
    return g


def compiled(g, cls):
    out = []
    for s in g.subjects(RDF.type, cls):
        rx = str(g.value(s, GHOST.regex))
        out.append((s, re.compile(rx, re.IGNORECASE)))
    return out


def run_matcher(g):
    """Write namesAI and functional references for every provision."""
    names = compiled(g, GHOST.NameTerm)
    patterns = compiled(g, GHOST.FunctionalPattern)
    strong_cues = compiled(g, GHOST.StrengtheningCue)
    weak_cues = compiled(g, GHOST.WeakeningCue)
    provisions = set(g.subjects(RDF.type, NAV.Provision)) | set(g.subjects(RDF.type, NAV.Definition)) \
        | set(g.subjects(RDF.type, NAV.RuleOfConstruction))
    # definition text by defined term, for "names AI through a definition in scope"
    def_text = {}
    for d, term in g.subject_objects(NAV.definesTerm):
        def_text[term] = str(g.value(d, NAV.sourceText) or "")

    log = []
    for p in sorted(provisions):
        text = str(g.value(p, NAV.sourceText) or "")
        found = [str(g.value(n, GHOST.regex)) and m.group(0)
                 for n, rx in names for m in [rx.search(text)] if m]
        if not found:
            for term in g.objects(p, NAV.usesDefinedTerm):
                dt_ = def_text.get(term, "")
                if any(rx.search(dt_) for _, rx in names):
                    found.append(f"(through the definition of '{g.value(term, NAV.termLabel)}')")
        g.set((p, GHOST.namesAI, Literal(bool(found))))
        for f in found:
            g.add((p, GHOST.namedTermFound, Literal(f)))

        hits = {}  # function -> (pattern, matched text, signal)
        for pat, rx in patterns:
            m = rx.search(text)
            if not m:
                continue
            fn = g.value(pat, GHOST.signalsFunction)
            sig = g.value(pat, GHOST.hasSignal)
            prev = hits.get(fn)
            if prev is None or (prev[2] != GHOST.Strong and sig == GHOST.Strong):
                hits[fn] = (pat, m.group(0), sig)
        if not hits:
            log.append((p, bool(found), 0, None, ""))
            continue
        s_cues = [c for c, rx in strong_cues if rx.search(text)]
        w_cues = [c for c, rx in weak_cues if rx.search(text)]
        has_strong = any(v[2] == GHOST.Strong for v in hits.values())
        if w_cues:
            conf, why = GHOST.Low, "a weakening cue points to a non-AI tool"
        elif len(hits) >= 2:
            conf, why = GHOST.High, f"{len(hits)} distinct AI functions"
        elif has_strong and s_cues:
            conf, why = GHOST.High, "a Strong pattern with a strengthening cue"
        else:
            conf, why = GHOST.Low, "a single pattern without enough supporting context"
        for fn, (pat, matched, sig) in sorted(hits.items()):
            r = URIRef(str(p) + "_ref_" + str(fn).split("#")[1])
            g.add((r, RDF.type, GHOST.FunctionalReference))
            g.add((p, GHOST.hasFunctionalReference, r))
            g.add((r, GHOST.matchesFunction, fn))
            g.add((r, GHOST.viaPattern, pat))
            g.add((r, GHOST.matchedText, Literal(matched)))
            g.add((r, GHOST.confidence, conf))
            g.add((r, GHOST.reason, Literal(why)))
            for c in s_cues + w_cues:
                g.add((r, GHOST.withCue, c))
        log.append((p, bool(found), len(hits), conf, why))
    return log


def reason(g):
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, axiomatic_triples=False,
                           datatype_axioms=False).expand(g)


def read_queries(path):
    text = open(path).read()
    prefix = "\n".join(l for l in text.splitlines() if l.startswith("PREFIX"))
    out = {}
    for block in text.split("#name:")[1:]:
        name, body = block.split("\n", 1)
        out[name.strip()] = prefix + "\n" + body
    return out


def table(rows, vars_):
    lines = ["| " + " | ".join(vars_) + " |", "| " + " | ".join("---" for _ in vars_) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(str(r[v]) if r[v] is not None else "" for v in vars_) + " |")
    return "\n".join(lines)


def category(g, p):
    t = set(g.objects(p, RDF.type))
    if GHOST.GhostAIIdentified in t:
        return "identified"
    if GHOST.GhostAIForReview in t:
        return "review"
    if GHOST.NamedAIProvision in t:
        return "named"
    return "none"


def main():
    g = load()
    base_count = len(g)
    log = run_matcher(g)
    reason(g)
    queries = read_queries(os.path.join(HERE, "queries.rq"))
    for t in g.query(queries["flag-possible-overlap"]):
        g.add(t)
    reason(g)  # possibleOverlapWith is symmetric

    shapes = Graph().parse(os.path.join(HERE, "shapes.ttl"), format="turtle")
    conforms, _, report_text = validate(g, shacl_graph=shapes, inference="none", advanced=True)

    checks = []

    def check(label, ok):
        checks.append((label, bool(ok)))

    # Test sentences
    for t in sorted(g.subjects(TEST.expected, None)):
        exp = str(g.value(t, TEST.expected))
        got = category(g, t)
        check(f"Test sentence {str(t).split('/')[-1]}: expected {exp}, got {got}", exp == got)
    # Demo records
    expect_norms = {
        REC.HR9715_2a_a: {NAV.Permission}, REC.HR9715_2a_b: {NAV.Permission},
        REC.HR9715_2a_d: {NAV.Prohibition}, REC.SB574_arb_a1: {NAV.Prohibition},
        REC.SB574_arb_a2: {NAV.Prohibition}, REC.SB574_arb_a3: {NAV.Prohibition, NAV.Obligation},
    }
    norm_classes = {NAV.Obligation, NAV.Permission, NAV.Prohibition, NAV.Recommendation}
    for p, exp in expect_norms.items():
        got = set(g.objects(p, RDF.type)) & norm_classes
        check(f"{str(p).split('/')[-1]}: reasoner derives {sorted(c.split('#')[1] for c in exp)}", got == exp)
    for p in [REC.HR9715_2a_a, REC.HR9715_2a_b, REC.HR9715_2a_d, REC.SB574_arb_a1,
              REC.SB574_arb_a2, REC.SB574_arb_a3, REC.SB574_arb_d]:
        check(f"{str(p).split('/')[-1]}: names AI, so it is not ghost AI language", category(g, p) == "named")
    check("HR9715_2a_e (rule of construction): no AI reference, no norm type",
          category(g, REC.HR9715_2a_e) == "none" and not (set(g.objects(REC.HR9715_2a_e, RDF.type)) & norm_classes))
    check("SB574_arb_a3 is a flagged provision routed to the Interpretation agent",
          (REC.SB574_arb_a3, RDF.type, NAV.FlaggedProvision) in g and (REC.SB574_arb_a3, RDF.type, NAV.RoutedToInterpretation) in g)
    check("Possible overlap flagged between H.R. 9715 (d) and SB 574 (a)(1), both directions",
          (REC.HR9715_2a_d, NAV.possibleOverlapWith, REC.SB574_arb_a1) in g and (REC.SB574_arb_a1, NAV.possibleOverlapWith, REC.HR9715_2a_d) in g)
    check("No real measure is classed as containing ghost AI language",
          not any(m for m in g.subjects(RDF.type, GHOST.MeasureWithGhostAI) if m != TEST.TestSet))
    check("Ghost AI provisions are routed to the Interpretation agent",
          all((p, RDF.type, NAV.RoutedToInterpretation) in g for p in g.subjects(RDF.type, GHOST.GhostAIProvision)))
    check("Every AI provision, by name or by function, refers to the AI concept",
          all((p, NAV.refersToConcept, GHOST.ArtificialIntelligence) in g
              for c in (GHOST.NamedAIProvision, GHOST.FunctionalAIProvision) for p in g.subjects(RDF.type, c)))
    check("SHACL validation conforms", conforms)

    # Negative test: a broken record must be caught by the validation rules.
    bad = Graph()
    for t in g:
        bad.add(t)
    bad.add((REC.HR9715_2a_b, NAV.exceptionCue, Literal(True)))   # cue with no linked exception
    bad.remove((REC.HR9715_2a_b, NAV.exceptionCue, Literal(False)))
    bad.add((REC.CA_SB574, NAV.hasTopicCode, URIRef("https://navigator.example.org/aaa/codebook#Z99")))
    d = BNode(); bad.add((REC.SB574_a3_narrow, NAV.selectedBy, d)); bad.add((d, RDF.type, NAV.ReviewerDecision))
    neg_conforms, neg_graph, neg_text = validate(bad, shacl_graph=shapes, inference="none", advanced=True)
    msgs = [str(o) for o in neg_graph.objects(None, URIRef("http://www.w3.org/ns/shacl#resultMessage"))]
    check("Validation catches an exception cue with no linked exception",
          any("exception cue" in m for m in msgs))
    check("Validation catches a topic code not in AAA's codebook", any("not in AAA's codebook" in m for m in msgs))
    check("Validation catches a reading selected without a complete reviewer decision",
          any("names its reviewer" in m for m in msgs) and any("cite the parts of the bill" in m for m in msgs))

    # Queries
    sections = []
    for name in ["ai-in-arbitration", "convergence-divergence", "why-classified",
                 "ghost-ai-identification", "review-queue", "measures-with-ghost-ai"]:
        res = g.query(queries[name])
        rows = list(res)
        sections.append((name, [str(v) for v in res.vars], rows))
    q = dict((n, rows) for n, _, rows in sections)
    check("Demo query returns provisions from both H.R. 9715 and SB 574",
          {str(r["bill"]) for r in q["ai-in-arbitration"]} >= {"H.R. 9715", "SB 574 (2025-2026)"})
    check("Review queue holds SB 574 (a)(3) and the low-confidence test matches",
          {"SB574_arb_a3", "T3", "T4", "T8"} <= {str(r["provision"]) for r in q["review-queue"]})

    os.makedirs(os.path.join(HERE, "build"), exist_ok=True)
    g.serialize(os.path.join(HERE, "build", "navigator-graph.ttl"), format="turtle")
    passed = sum(ok for _, ok in checks)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with open(os.path.join(HERE, "build", "test-report.md"), "w") as f:
        f.write(f"# Knowledge graph build and test report\n\nBuilt {stamp}. "
                f"{base_count} asserted triples; {len(g)} after matching and reasoning.\n\n")
        f.write(f"## Checks: {passed} of {len(checks)} passed\n\n")
        for label, ok in checks:
            f.write(f"- {'PASS' if ok else 'FAIL'}: {label}\n")
        f.write("\n## Matcher log\n\n| Provision | Names AI | AI functions found | Confidence | Reason |\n| --- | --- | --- | --- | --- |\n")
        for p, named, n, conf, why in log:
            f.write(f"| {str(p).split('/')[-1]} | {'yes' if named else 'no'} | {n} | "
                    f"{str(conf).split('#')[1] if conf else ''} | {why} |\n")
        for name, vars_, rows in sections:
            f.write(f"\n## Query: {name}\n\n{table(rows, vars_) if rows else '(no rows)'}\n")
        f.write("\n## SHACL validation\n\n```\n" + report_text.strip() + "\n```\n")
    for label, ok in checks:
        print(("PASS " if ok else "FAIL ") + label)
    print(f"{passed}/{len(checks)} checks passed; {base_count} asserted -> {len(g)} triples")
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
