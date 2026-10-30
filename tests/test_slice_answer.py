"""Answer pipeline and review flow with a fake model (deterministic, no Ollama needed)."""

from __future__ import annotations

import pytest

from navigator.slice import answer as A
from navigator.slice import context, review
from navigator.slice.ontology import NAV, iri

ROOT = context.ROOT
pytestmark = pytest.mark.skipif(
    not (ROOT / "data" / "bills").exists() or not (ROOT / "ontology" / "aaa_codes.ttl").exists(),
    reason="slice data not generated")

NAMES = {"aliases": {"US-federal": ["federal", "congress"]}, "any_state": ["state", "states"],
         "states": {"US-CA": "california", "US-NY": "new york"}}


class FakeTasks:
    def __init__(self, route, sentences=None):
        self._route, self._sentences = route, sentences

    def route(self, *_):
        return self._route

    def narrate(self, question, facts):
        if self._sentences is not None:
            return self._sentences
        return [f"Fact {k + 1}. [cite:{f['cite']}]" for k, f in enumerate(facts)] + ["An uncited claim."]


def route(**kw):
    base = {"type": "lookup", "subject": "", "codes": [], "keywords": [], "jurisdictions": [], "bills": [],
            "status": "any", "window": "", "missing": ""}
    return {**base, **kw}


@pytest.fixture(scope="module")
def ctx():
    return context.load({"decisions": ROOT / "data" / "review" / "__none__.ttl"})


def test_resolve_jurisdictions_uses_the_data():
    assert A.resolve_jurisdictions([], ["US-federal"], NAMES) == (["US-federal"], [])
    assert A.resolve_jurisdictions(["federal"], ["US-federal"], NAMES) == (["US-federal"], [])
    assert A.resolve_jurisdictions(["states"], ["US-federal"], NAMES) == ([], ["state"])
    assert A.resolve_jurisdictions(["California"], ["US-federal", "US-CA"], NAMES) == (["US-CA"], [])


def test_states_question_gets_a_not_loaded_note_built_from_data(ctx):
    ans = A.ask("Which states restrict AI in arbitral decision-making?", ctx,
                FakeTasks(route(codes=["H05"], jurisdictions=["states"])))
    assert ans.jurisdictions_searched == list(ctx.jurisdictions)  # falls back to what is loaded
    assert ans.findings[0].startswith("State bills aren't loaded yet") and "closest" in ans.findings[0]
    note = ans.notes[0]
    label = ctx.config["jurisdictions"][ctx.jurisdictions[0]]["label"]
    assert f"Only {label} bills are loaded so far" in note and "state" in note


def test_lookup_cites_the_arbitration_section_and_verifier_drops_uncited(ctx):
    ans = A.ask("Which federal bills address AI in arbitration or dispute resolution?", ctx,
                FakeTasks(route(codes=["H05", "H06"], keywords=["arbitration"])))
    assert "us-fed/119/hr/9715/sec-2" in ans.citations
    c = ans.citations["us-fed/119/hr/9715/sec-2"]
    assert "H05" in c["fact"] and "pending review" in c["fact"] and c["on_boundary"]
    assert ans.rejected == ["An uncited claim."]
    assert all(A.CITE.search(s) for s in ans.sentences)


def test_arbitration_question_also_finds_bills_by_impact_wording(ctx):
    ans = A.ask("Which federal bills address AI in arbitration or dispute resolution?", ctx,
                FakeTasks(route(codes=["H05", "H06"], keywords=["arbitration"])))
    bills = {c["bill"] for c in ans.citations.values()}
    assert {"H.R. 9715", "H.R. 4640", "H.R. 8229"} <= bills
    impact = next(c for c in ans.citations.values() if c["bill"] == "H.R. 4640")
    assert "arbitration impact wording" in impact["fact"] and "Limits on arbitration" in impact["fact"]
    assert "H05" in ans.citations["us-fed/119/hr/9715/sec-2"]["fact"]  # topic fact still first-class


def test_non_arbitration_question_only_uses_terms_in_its_code_area(ctx):
    assert not A.about_arbitration("How is AI used in hiring?", route(keywords=["hiring"]))
    ans = A.ask("Which bills address deepfakes?", ctx, FakeTasks(route(keywords=["deepfake"])))
    assert all("arbitration impact wording" not in c["fact"] for c in ans.citations.values())


def test_verifier_rejects_unknown_citations():
    keep, drop = A.verify(["Real. [cite:a]", "Made up. [cite:zzz]", "Mixed. [cite:a] [cite:zzz]", "None."], {"a"})
    assert keep == ["Real. [cite:a]"] and len(drop) == 3


def test_verifier_requires_a_cite_for_every_bill_named():
    bills = {"H.R. 4640": "us-fed/119/hr/4640", "S. 4855": "us-fed/119/s/4855", "S. 485": "us-fed/119/s/485"}
    valid = {"us-fed/119/hr/4640/sec-2", "us-fed/119/s/4855/sec-4"}
    both = "H.R. 4640 and S. 4855 bar arbitration. [cite:us-fed/119/hr/4640/sec-2] [cite:us-fed/119/s/4855/sec-4]"
    one = "H.R. 4640 and S. 4855 bar arbitration. [cite:us-fed/119/s/4855/sec-4]"
    keep, drop = A.verify([both, one], valid, bills)
    assert keep == [both] and drop == [one]
    assert A.bills_named("S. 4855 applies. [cite:us-fed/119/s/485]", bills) == {"us-fed/119/s/4855"}  # not S. 485
    assert A.bills_named("H.R.4640 applies.", bills) == {"us-fed/119/hr/4640"}


def test_cited_bills_the_answer_missed_get_a_closing_line():
    bills = {"H.R. 4640": "us-fed/119/hr/4640", "S. 4855": "us-fed/119/s/4855"}
    facts = {"us-fed/119/hr/4640/sec-2": {"bill": "H.R. 4640", "section": "Sec. 2"},
             "us-fed/119/hr/4640/sec-3": {"bill": "H.R. 4640", "section": "Sec. 3"},
             "us-fed/119/s/4855/sec-4": {"bill": "S. 4855", "section": "Sec. 4"}}
    said = ["H.R. 4640 bars arbitration. [cite:us-fed/119/hr/4640/sec-2]"]
    line = A.missed_bills_line(said, facts, bills)
    assert line == "Also matched, not covered above: S. 4855 Sec. 4 [cite:us-fed/119/s/4855/sec-4]."
    assert A.verify([line], set(facts), bills)[0] == [line]  # the line passes the verifier itself
    assert A.missed_bills_line(said + [line], facts, bills) == ""


def test_ask_appends_the_missed_bills_line(ctx):
    ans = A.ask("Which federal bills address AI in arbitration or dispute resolution?", ctx,
                FakeTasks(route(codes=["H05", "H06"], keywords=["arbitration"]),
                          sentences=["H.R. 9715 lets parties use AI in arbitration. [cite:us-fed/119/hr/9715/sec-2]"]))
    assert ans.sentences[-1].startswith("Also matched, not covered above:") and "H.R. 4640" in ans.sentences[-1]
    assert all(A.CITE.search(s) for s in ans.sentences)


def test_missing_slots_get_one_follow_up_question(ctx):
    assert A.ask("Compare these bills", ctx, FakeTasks(route(type="comparison"))).follow_up
    assert A.ask("What about it?", ctx, FakeTasks(route())).follow_up


def test_comparison_and_trend_produce_cited_facts(ctx):
    cmp_ = A.ask("Compare H.R. 6266 and S. 3193", ctx,
                 FakeTasks(route(type="comparison", bills=["H.R. 6266", "S. 3193"])))
    assert {c["bill_id"] for c in cmp_.citations.values()} == {"us-fed/119/hr/6266", "us-fed/119/s/3193"}
    assert all("/sec-" in k for k in cmp_.citations)  # cited to provisions, not bills
    assert [r["bill"] for r in cmp_.grid] == ["H.R. 6266", "S. 3193"]
    cells = [c for r in cmp_.grid for cs in r["cells"].values() for c in cs]
    assert cells and all(c["cite"] in cmp_.citations or c["cite"] in cmp_.cell_citations for c in cells)
    tr = A.ask("How has AI in public services legislation trended?", ctx, FakeTasks(route(type="trend", codes=["H"])))
    assert tr.citations and all("/sec-" in k or "/div-" in k for k in tr.citations)
    assert all(len(v["cites"]) == len(v["bills"]) for v in tr.citations.values())  # one cite per bill
    assert any("Window" in n for n in tr.notes)


def test_toggling_labels_to_accepted_only_drops_pending_labels(ctx):
    r = route(codes=["H05"], keywords=[])
    allv = A.ask("Which bills address H05?", ctx, FakeTasks(dict(r)))
    acc = A.ask("Which bills address H05?", ctx, FakeTasks(dict(r)), overrides={"labels": "accepted"})
    assert "us-fed/119/hr/9715/sec-2" in allv.citations and allv.defaults["labels"] == "all"
    assert "us-fed/119/hr/9715/sec-2" not in acc.citations and acc.defaults["labels"] == "accepted"


def test_review_decision_is_written_back_as_triples(ctx, tmp_path):
    path = tmp_path / "decisions.ttl"
    g = ctx.graph
    pid = "us-fed/119/hr/9715/sec-2"
    assert "H05" in next(p for p in review.pending(g) if p["provision"] == pid)["pending_topics"]
    review.decide(g, path, pid, "accept_topic", "Sec. 2 adds 9 U.S.C. 2a on AI use in arbitration.", "tester", topic="H05")
    assert (iri(pid), NAV.hasTopic, None) in g and path.read_text().count("ReviewDecision") == 1
    assert "H05" not in next((p for p in review.pending(g) if p["provision"] == pid), {"pending_topics": []})["pending_topics"]
    with pytest.raises(ValueError):
        review.decide(g, path, pid, "chosen", "", "tester", reading="A")  # rationale required
