"""Ghost AI language route (navigator.tagging.ghost_ai) against the Ghost AI language model V3.3.2.

The expected results come from the model's own files (navigator-models/test-fixtures.ttl and
records.ttl), so if the model's patterns change, these tests follow the model, not a copy of it.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys

import pytest
from rdflib import Graph, Namespace

from navigator.tagging.ghost_ai import MODEL_DIR, GhostMatcher

NAV = Namespace("https://navigator.example.org/ont/core#")
TEST = Namespace("https://navigator.example.org/test/")
REC = Namespace("https://navigator.example.org/record/")

pytestmark = pytest.mark.skipif(not (MODEL_DIR / "ghost-ai-patterns.ttl").exists(), reason="navigator-models missing")


@pytest.fixture(scope="module")
def matcher():
    return GhostMatcher.from_model()


def _fixtures():
    if not (MODEL_DIR / "test-fixtures.ttl").exists():
        return []
    g = Graph().parse(MODEL_DIR / "test-fixtures.ttl", format="turtle")
    return sorted((str(t).rsplit("/", 1)[-1], str(g.value(t, NAV.sourceText)), str(exp))
                  for t, exp in g.subject_objects(TEST.expected))


FIXTURES = _fixtures()


def test_model_has_eight_test_sentences():
    assert len(FIXTURES) == 8


@pytest.mark.parametrize("name,text,expected", FIXTURES, ids=[f[0] for f in FIXTURES])
def test_model_test_sentences(matcher, name, text, expected):
    r = matcher.match(text)
    assert r.category == expected, f"{name}: {r.as_dict()}"
    if expected in ("identified", "review"):
        assert r.references and all(ref.matched.lower() in text.lower() for ref in r.references)


def test_real_records_name_ai_so_are_not_ghost(matcher):
    g = Graph().parse(MODEL_DIR / "records.ttl", format="turtle")
    for local in ("HR9715_2a_a", "HR9715_2a_b", "HR9715_2a_d", "SB574_arb_a1", "SB574_arb_a2", "SB574_arb_a3"):
        assert matcher.match(str(g.value(REC[local], NAV.sourceText))).category == "named", local
    assert matcher.match(str(g.value(REC.HR9715_2a_e, NAV.sourceText))).category == "none"


def test_bare_ai_is_case_sensitive(matcher):
    # Lowercase "ai" (or "Ai") is not the abbreviation; the bare "AI" is a Strong named-AI term.
    assert matcher.names_ai("The agency shall use AI to triage claims.")
    assert not matcher.names_ai("The chairman shall convene the panel.")
    assert not matcher.names_ai("Ai Weiwei spoke.")


def test_our_own_terms_make_it_named(matcher):
    text = "A covered entity that uses a computational process that learns from data to make predictions."
    assert matcher.match(text).category == "identified"
    assert matcher.match(text, names_ai=True).category == "named"


def test_weakening_cue_never_identifies(matcher):
    r = matcher.match("The Secretary shall publish pricing tables that make recommendations and operate "
                      "without human intervention in software.")
    assert len(r.references) >= 2 and r.weakening and r.category == "review"


@pytest.mark.skipif(importlib.util.find_spec("owlrl") is None, reason="owlrl not installed (pip install owlrl)")
def test_model_build_passes_all_checks(tmp_path):
    """The model's own build (matcher + OWL 2 RL reasoner + SHACL + queries) still passes. Runs on a
    copy, because the build writes build/ next to the model files."""
    copy = shutil.copytree(MODEL_DIR, tmp_path / "navigator-models", ignore=shutil.ignore_patterns("build"))
    r = subprocess.run([sys.executable, "tools/build.py"], cwd=copy, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
