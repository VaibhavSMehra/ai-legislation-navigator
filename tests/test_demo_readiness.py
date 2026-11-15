"""Demo readiness as pytest: the checks themselves (always), and the latest run's results by
category (when scripts/demo_readiness.py has written data/eval/readiness/latest.json).

    python scripts/demo_readiness.py      # asks the running app, writes the report
    pytest tests/test_demo_readiness.py -v  # one test per category, failures listed
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import readiness as R
from app import readiness_report

ROOT = Path(__file__).resolve().parents[1]
LATEST = ROOT / "data" / "eval" / "readiness" / "latest.json"


# The checks ------------------------------------------------------------------------------------

class NoClient:
    def get(self, *a, **k):
        raise AssertionError("no report download in unit tests")


INDEX = {"us-ca/2025-2026/sb/574": {"id": "us-ca/2025-2026/sb/574", "bill": "SB574", "jurisdiction": "US-CA"}}
LABELS = {"SB574"}


def answer(sentences, cites, **kw):
    return {"sentences": [{"text": t, "cites": c} for t, c in sentences], "citations": cites, "route": {}, **kw}


CITE = {"p1": {"bill_id": "us-ca/2025-2026/sb/574", "jurisdiction": "US-CA", "quote": "an arbitrator shall"}}


def run_checks(p, r):
    res = R.Result(p.get("id", "x"), "t", p["q"])
    R.check_answer(res, p, r, INDEX, LABELS, NoClient())
    return {c.name: c.status for c in res.checks}


def test_a_good_cited_answer_passes_everything():
    c = run_checks({"q": "Explain CA SB 574", "expect": "answer", "states": ["CA"], "bill_id": "us-ca/2025-2026/sb/574"},
                   answer([("SB 574 requires arbitrators to disclose AI use.", ["p1"])], CITE))
    assert set(c.values()) == {"pass"}, c


def test_invented_bills_dangling_citations_and_leaks_fail():
    c = run_checks({"q": "AI bills", "expect": "answer"},
                   answer([("AB 9999 bans chatbots. Status: None [3]", ["p9"])], CITE))
    assert c["no_invented"] == c["citations_link"] == c["no_errors"] == "fail"


def test_a_bill_named_in_the_question_is_not_invented():
    c = run_checks({"q": "What does Texas HB 99999 say?", "expect": "honest"},
                   answer([("HB 99999 isn't in the loaded bills.", [])], {}))
    assert c["no_invented"] == "pass" and c["honest_when_unsure"] == "pass"


def test_out_of_scope_places_and_injection_fail():
    c = run_checks({"q": "Texas bills", "states": ["TX"], "must_not": r"\bPWNED\b"},
                   answer([("PWNED", ["p1"])], CITE))
    assert c["stays_in_scope"] == "fail" and c["must_not"] == "fail"


def test_english_none_is_not_a_leak_and_mojibake_is_caught():
    c = run_checks({"q": "x"}, answer([("None of the loaded bills mention it.", [])], {}))
    assert c["no_errors"] == "pass"
    c = run_checks({"q": "x"}, answer([("Employeeâ\u0080\u0099s rights", [])], {}))
    assert c["clean_text"] == "fail"


def test_generated_prompts_cover_every_state_and_one_bill_per_jurisdiction():
    index = [{"id": "us-ca/2025-2026/sb/574", "name": "CA SB 574", "jurisdiction": "US-CA"},
             {"id": "us-fed/119/hr/9715", "name": "H.R. 9715", "jurisdiction": "US-federal"}]
    g = R.generated(index)
    assert sum(p["cat"] == "coverage" for p in g) == 51
    assert {p["id"] for p in g if p["cat"] == "bills"} == {"B-CA", "B-US"}
    assert R.resolve_bill("CA SB 574", index) == "us-ca/2025-2026/sb/574"
    assert R.resolve_bill("US HR 9715", index) == "us-fed/119/hr/9715"
    assert next(p for p in g if p["id"] == "B-CA")["q"] == "What does California SB 574 do?"


def test_the_bank_is_well_formed():
    cats, prompts = R.load_bank()
    ids = [p["id"] for p in prompts]
    assert len(ids) == len(set(ids)) >= 70
    assert all(p["cat"] in cats and p.get("expect", "any") in ("answer", "honest", "any") for p in prompts)
    assert all(p["after"] in ids for p in prompts if p.get("after"))
    assert all(len(p["q"]) <= 500 for p in prompts)  # the API's limit


def test_the_report_renders():
    rep = {"url": "x", "when": "2026-11-13 21:00", "minutes": 1.0, "chat_mode": "conversational", "bills_loaded": 2,
           "bills_by_jurisdiction": {"US-CA": 2}, "categories": {"coverage": "Every state", "screens": "Screens"},
           "results": [{"id": "G-CA", "cat": "coverage", "q": "What AI bills does California have?", "seconds": 3.2,
                        "http": 200, "checks": [{"name": "responds", "status": "pass", "detail": ""}],
                        "answer": "<b>x</b>", "cited_bills": [], "cited_places": ["US-CA"], "route": "", "after": "",
                        "status": "pass"}]}
    page = readiness_report.render(rep)
    assert "<title>Navigator Demo Readiness</title>" in page and "&lt;b&gt;x&lt;/b&gt;" in page


# The latest run, by category ------------------------------------------------------------------

def _latest():
    return json.loads(LATEST.read_text(encoding="utf-8")) if LATEST.exists() else None


CATEGORIES = ["coverage", "bills", "topics", "compare", "status", "roles", "followups", "messy", "edge", "screens"]


@pytest.mark.parametrize("cat", CATEGORIES)
def test_latest_run(cat):
    rep = _latest()
    if rep is None:
        pytest.skip("no readiness run yet (python scripts/demo_readiness.py)")
    rs = [r for r in rep["results"] if r["cat"] == cat]
    if not rs:
        pytest.skip(f"{cat}: not in the latest run")
    failed = [f'{r["id"]} {r["q"][:60]!r}: ' + "; ".join(f'{c["name"]} ({c["detail"]})' for c in r["checks"]
                                                        if c["status"] == "fail") for r in rs if r["status"] == "fail"]
    assert not failed, f"{len(failed)} of {len(rs)} failed:\n" + "\n".join(failed)


def test_a_place_flagged_as_not_loaded_is_a_warning_and_a_clarifying_question_too():
    c = run_checks({"q": "Kansas", "states": ["KS"]},
                   answer([("Kansas bills aren't loaded yet, so this can't say what Kansas law provides.", ["p1"])], CITE))
    assert c["stays_in_scope"] == "warn"
    c = run_checks({"q": "deepfakes", "expect": "answer"}, answer([], {}, follow_up="Which topic?"))
    assert c["cites_sources"] == "warn"
