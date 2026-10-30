"""TORF (navigator.torf): scoring, saturation, competing interpretations, the graph overlay and
TORF review decisions.

The constants here are made up for the tests (they are NOT the TORF values, which stay in the
gitignored config/torf_constants.yaml), and the trees are hand-written Penn brackets, so these
tests need neither the real constants nor the Stanza parser.
"""

from __future__ import annotations

import math

import pytest
from rdflib import Graph, Literal, RDF

from navigator.slice import review
from navigator.slice.ontology import NAV, iri
from navigator.torf import constants as K
from navigator.torf import interpret as I
from navigator.torf import overlay, score as S
from navigator.torf.trees import Sentence, Word, parse_bracketed

TEST = {
    "version": "test", "source": "made up for tests", "preliminary": True,
    "modals": [{"phrase": "shall not", "iota": -0.9}, {"phrase": "may not", "iota": -0.6},
               {"phrase": "shall", "iota": 0.9}, {"phrase": "may", "iota": 0.4}, {"phrase": "will", "iota": 0.8}],
    "default_iota": 0.4, "negated_subject": {"shall": "shall not", "may": "may not"},
    "verb_classes": [{"type": "Fortificative", "beta": 0.8, "lemmas": ["protect"]},
                     {"type": "Generative", "beta": 0.7, "lemmas": ["grant", "establish"]},
                     {"type": "Obligative", "beta": -0.5, "lemmas": ["require", "disclose"]},
                     {"type": "Extinctive", "beta": -0.8, "lemmas": ["prohibit"]}],
    "decay": 0.5,
    "zones": [{"name": "Strongly generative", "min": 0.6, "max": math.inf},
              {"name": "Mildly generative", "min": 0.25, "max": 0.6},
              {"name": "Neutral", "min": -0.25, "max": 0.25},
              {"name": "Mildly restrictive", "min": -0.6, "max": -0.25},
              {"name": "Strongly restrictive", "min": -math.inf, "max": -0.6}],
    "neutral_band": 0.25, "priority": 0.6, "epsilon": 0.05, "theta": 0.3, "coverage_cap": 4,
    "scope_weights": {"parsed": 0.7, "alternative": 0.3}, "qualifier_weights": {"last_item": 0.5, "every_item": 0.5},
    "context_sensitive": [
        {"phrase": "subject to", "choices": [{"beta": -0.3, "weight": 0.6, "reading": "a limit"},
                                             {"beta": -0.5, "weight": 0.4, "reading": "a condition"}]},
        {"phrase": "will", "choices": [{"iota": 0.8, "weight": 0.7, "reading": "a duty"},
                                       {"iota": 0.4, "weight": 0.3, "reading": "a prediction"}]}],
}
LEMMA = {"protects": "protect", "granted": "grant", "grants": "grant", "prohibits": "prohibit", "means": "mean",
         "discloses": "disclose", "restricts": "restrict"}


@pytest.fixture(scope="module")
def C():
    return K.from_dict(TEST)


def sent(bracket: str) -> tuple[str, Sentence]:
    """A Sentence from a bracketed tree; words joined by single spaces give the text offsets."""
    tree = parse_bracketed(bracket)
    leaves = [(n.parent.label, n.label) for n in tree.walk() if n.is_leaf]
    words, pos = [], 0
    for tag, w in leaves:
        words.append(Word(w, LEMMA.get(w.lower(), w.lower()), tag, pos, pos + len(w)))
        pos += len(w) + 1
    return " ".join(w for _, w in leaves), Sentence(tree, words, 0, pos - 1)


SHALL_PROTECT = "(ROOT (S (NP (DT The) (NN agency)) (VP (MD shall) (VP (VB protect) (NP (NNS consumers)))) (. .)))"
NO_PERSON = ("(ROOT (S (NP (DT No) (NN person)) (VP (MD shall) (VP (VB deploy) (NP (NP (DT a) (NN model)) "
             "(SBAR (WHNP (WDT that)) (S (VP (VBZ prohibits) (NP (NN access)))))))) (. .)))")
COORD = ("(ROOT (S (NP (DT The) (NNP Secretary)) (VP (MD shall) (VP (VP (VB establish) (NP (DT a) (NN program))) "
         "(CC and) (VP (VB prohibit) (NP (DT the) (NN use))))) (. .)))")


def test_shall_protect_scores_beta_times_iota(C):
    text, s = sent(SHALL_PROTECT)
    ops = S.operators(s, C)
    assert [(o.phrase, o.iota) for o in ops] == [("shall", 0.9)]
    contribs = S.contributions(s, ops, C)
    assert [(c.lemma, c.operator) for c in contribs] == [("protect", 0)]
    assert S.tonal_inference(s, ops, contribs, C) == pytest.approx(0.8 * 0.9)
    assert C.zone(0.72) == "Strongly generative" and C.side(0.72) == 1 and C.side(0.1) == 0


def test_no_person_shall_reads_as_shall_not_and_stops_at_a_relative_clause(C):
    text, s = sent(NO_PERSON)
    ops = S.operators(s, C)
    assert ops[0].applied == "shall not" and ops[0].iota == -0.9
    contribs = S.contributions(s, ops, C)
    # "prohibits" describes the model (inside SBAR): default iota, not the operator's.
    assert [(c.lemma, c.operator) for c in contribs] == [("prohibit", None)]
    assert S.tonal_inference(s, ops, contribs, C) == pytest.approx(-0.8 * 0.4)


def test_verbs_in_a_definition_describe_and_are_not_scored(C):
    k = K.from_dict({**TEST, "verb_classes": TEST["verb_classes"] + [
        {"type": "Clarificative", "beta": 0.1, "lemmas": ["mean"]}]})
    text, s = sent("(ROOT (S (NP (DT The) (NN term) (NN platform)) (VP (VBZ means) (NP (NP (DT a) (NN service)) "
                   "(SBAR (WHNP (WDT that)) (S (VP (VBZ grants) (NP (NNS accounts))))))) (. .)))")
    contribs = S.contributions(s, S.operators(s, k), k)
    assert [c.lemma for c in contribs] == ["mean"]  # "grants" describes the service: not scored


def test_saturation_recurrence(C):
    assert S.saturation([1.0, 0.0, -0.5], C, 0.0) == [1.0, 0.5, -0.25]
    assert S.saturation([0.0], C, 2.0) == [1.0]


def test_operator_over_coordination_is_a_scope_ambiguity(C):
    text, s = sent(COORD)
    ops = S.operators(s, C)
    contribs = S.contributions(s, ops, C)
    dims = I.dimensions(s, text, ops, contribs, C)
    assert [d.source for d in dims] == ["scope"]
    st = I.interpretation_set(0, s, text, ops, contribs, dims, C, S.tonal_inference(s, ops, contribs, C), 0.0, [])
    tis = sorted(r["ti"] for r in st["readings"])
    # parsed: (0.7 - 0.8) * 0.9 = -0.09; narrow: 0.7 * 0.9 - 0.8 * 0.4 = 0.31
    assert tis == pytest.approx([-0.09, 0.31])
    assert st["D"] == pytest.approx(0.4) and st["surfaced"] and not st["M"] and st["collapsed_to"] is None
    assert st["readings"][0]["text"].startswith("“shall” reaches every listed action")


def test_qualifier_is_lexical_and_small_divergence_collapses(C):
    text, s = sent("(ROOT (S (NP (DT The) (NN agency)) (VP (MD shall) (VP (VB protect) (NP (NNS consumers)) "
                   "(, ,) (ADJP (JJ subject) (PP (TO to) (NP (NN law)))))) (. .)))")
    ops = S.operators(s, C)
    contribs = S.contributions(s, ops, C)
    assert [c.kind for c in contribs] == ["verb", "qualifier"]
    dims = I.dimensions(s, text, ops, contribs, C)
    st = I.interpretation_set(0, s, text, ops, contribs, dims, C, S.tonal_inference(s, ops, contribs, C), 0.0, [])
    assert st["sources"] == ["lexical"] and st["D"] == pytest.approx(0.18)
    assert not st["surfaced"] and st["collapsed_to"] == "I1"  # below theta: the likelier reading, alternatives kept


def test_materiality_when_readings_cross_the_divide(C):
    text, s = sent("(ROOT (S (NP (DT The) (NN fund)) (VP (MD will) (VP (VB grant) (NP (NNS awards)))) (. .)))")
    ops = S.operators(s, C)
    contribs = S.contributions(s, ops, C)
    dims = I.dimensions(s, text, ops, contribs, C)
    assert [d.source for d in dims] == ["lexical"]  # "will": a duty or a prediction
    st = I.interpretation_set(0, s, text, ops, contribs, dims, C, S.tonal_inference(s, ops, contribs, C), 0.0,
                              [0.0, 0.0])
    assert [r["ti"] for r in st["readings"]] == pytest.approx([0.56, 0.28])
    assert st["R"] == 2 and not st["M"]  # the 0.28 gap carries on: 0.14, then 0.07, both >= epsilon
    flip = {**TEST, "context_sensitive": [{"phrase": "will", "choices": [
        {"iota": 0.8, "weight": 0.7, "reading": "a duty"}, {"iota": -0.5, "weight": 0.3, "reading": "a bar"}]}]}
    cm = K.from_dict(flip)
    ops_m = S.operators(s, cm)
    con_m = S.contributions(s, ops_m, cm)
    sm = I.interpretation_set(0, s, text, ops_m, con_m, I.dimensions(s, text, ops_m, con_m, cm), cm,
                              S.tonal_inference(s, ops_m, con_m, cm), 0.0, [])
    assert sm["M"] and sm["surfaced"]  # 0.56 generative vs -0.35 restrictive: a person must decide
    c2 = K.from_dict({**TEST, "theta": 1.0})
    neg = "(ROOT (S (NP (DT The) (NN fund)) (VP (MD will) (VP (VB prohibit) (NP (NNS awards)))) (. .)))"
    t3, s3 = sent(neg)
    assert I.interpretation_set(0, s3, t3, S.operators(s3, c2), S.contributions(s3, S.operators(s3, c2), c2),
                                I.dimensions(s3, t3, S.operators(s3, c2), S.contributions(s3, S.operators(s3, c2), c2), c2),
                                c2, -0.64, 0.0, [])["surfaced"] is False  # same side, D 0.32 < theta 1.0


def test_threshold_reading_needs_a_scored_sentence(C):
    text, s = sent("(ROOT (S (NP (DT The) (NN agency)) (VP (MD shall) (VP (VB deploy) (NP (DT the) (NN tool)))) (. .)))")
    ops = S.operators(s, C)
    contribs = S.contributions(s, ops, C)
    assert contribs == []  # "deploy" isn't in the dictionary: unscored, not neutral
    assert I.interpretation_set(0, s, text, ops, contribs, [], C, 0.0, 2.0, []) is None


def test_analyze_reports_sentences_sets_and_headline(C):
    t1, s1 = sent(SHALL_PROTECT)
    t2, s2 = sent(COORD)
    text = t1 + " " + t2
    off = len(t1) + 1
    for w in s2.words:
        w.start += off
        w.end += off
    s2.start, s2.end = s2.words[0].start, s2.words[-1].end
    r = I.analyze(text, [s1, s2], C, s0=0.0)
    assert [x["ti"] for x in r["sentences"]] == pytest.approx([0.72, -0.09])
    assert r["sentences"][1]["saturation"] == pytest.approx(-0.09 + 0.72 * 0.5)
    assert r["headline"]["sentence"] == 0 and len(r["sets"]) == 1 and r["sets"][0]["sentence"] == 1
    assert text[r["sets"][0]["start"]:r["sets"][0]["end"]].startswith("The Secretary shall establish")


@pytest.fixture()
def graph_with_torf(C):
    t, s = sent(COORD)
    g = Graph()
    prov, bill = iri("us-fed/119/hr/1/sec-2"), iri("us-fed/119/hr/1")
    g.add((bill, RDF.type, NAV.Bill))
    g.add((bill, NAV.nodeId, Literal("us-fed/119/hr/1")))
    g.add((bill, NAV.hasProvision, prov))
    g.add((prov, RDF.type, NAV.Provision))
    g.add((prov, NAV.nodeId, Literal("us-fed/119/hr/1/sec-2")))
    g.add((prov, NAV.text, Literal(t)))
    results = {"run": {"parser": "test", "constants_version": "test", "constants_hash": "x", "preliminary": True},
               "provisions": {"us-fed/119/hr/1/sec-2": I.analyze(t, [s], C)}}
    return g, results, t


def test_overlay_writes_interpretation_sets_and_view(graph_with_torf):
    g, results, text = graph_with_torf
    assert overlay.add(g, results) == 1
    sets = list(g.objects(iri("us-fed/119/hr/1/sec-2"), NAV.hasInterpretationSet))
    assert len(sets) == 1 and g.value(sets[0], NAV.surfaced).toPython() is True
    readings = list(g.objects(sets[0], NAV.hasInterpretation))
    assert len(readings) == 2 and all((a, NAV.competesWith, b) in g for a in readings for b in readings if a != b)
    v = overlay.view(results, "us-fed/119/hr/1/sec-2", text)
    assert v["surfaced"] == 1 and v["sets"][0]["id"] == "us-fed/119/hr/1/sec-2#torf/s0"
    assert v["sets"][0]["text"].startswith("The Secretary") and v["preliminary"] is True


def test_torf_decision_records_the_chosen_interpretation(graph_with_torf):
    g, results, _ = graph_with_torf
    overlay.add(g, results)
    review.decide(g, None, "us-fed/119/hr/1/sec-2", "chosen", "the duty reaches both actions", "tester",
                  reading="torf/s0/I1", item="torf/s0", cited=["us-fed/119/hr/1/sec-2"])
    assert ("us-fed/119/hr/1/sec-2", "torf/s0") in review.decided_items(g)
    chosen = iri("us-fed/119/hr/1/sec-2/torf/s0/I1")
    assert g.value(chosen, NAV.selectedBy) is not None


def test_constants_missing_or_off_means_no_torf(tmp_path, monkeypatch):
    assert K.load(tmp_path / "missing.yaml") is None
    monkeypatch.setenv("TORF", "off")
    assert K.load() is None
    assert overlay.load(Graph()) is None
