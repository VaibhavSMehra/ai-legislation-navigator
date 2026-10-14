"""Tests for AI-mention windows, classification rules, and tiers (rules, not accuracy)."""

from __future__ import annotations

from pathlib import Path

import yaml

from navigator.parse.keywords import compile_terms
from navigator.parse.provisions import Provision
from navigator.tagging.legal_effect import Lexicon
from navigator.tagging.mentions import (
    NEARBY_OPERATIVE, MentionFinder, classify, group_sections, sentence_spans, tier,
)

CONFIG = Path(__file__).resolve().parents[1] / "config"
LEX = Lexicon.from_yaml(CONFIG / "legal_effect_lexicon.yaml")
AI = compile_terms(yaml.safe_load((CONFIG / "terms.yaml").read_text(encoding="utf-8"))["terms"])
RULES = yaml.safe_load((CONFIG / "demo_rules.yaml").read_text(encoding="utf-8"))
FINDER = MentionFinder(AI, LEX, RULES)


def prov(body, section="Sec. 3", label=None, heading="Requirements", subheading="", kind="subsection", defs=False):
    return Provision(label or section, heading, subheading, body, kind, defs, section, body)


def sentences(text):
    return [text[s:e] for s, e in sentence_spans(text)]


def test_sentences_split_at_periods_only_and_skip_abbreviations():
    text = ("The Secretary shall— (1) review AI; and (2) report. See 15 U.S.C. 9401 and the U.S. Government. "
            "Pub. L. 116–283 applies. Done.")
    assert sentences(text) == [
        "The Secretary shall— (1) review AI; and (2) report.",
        "See 15 U.S.C. 9401 and the U.S. Government.",
        "Pub. L. 116–283 applies.",
        "Done.",
    ]


def test_provisions_break_sentences_and_sections_bound_windows():
    secs = group_sections([
        prov("(a) First part without a period", label="Sec. 3(a)"),
        prov("(b) Second part.", label="Sec. 3(b)"),
        prov("Other section.", section="Sec. 4"),
    ])
    assert [s.label for s in secs] == ["Sec. 3", "Sec. 4"]
    assert [secs[0].text[s:e] for s, e in secs[0].sentences] == ["(a) First part without a period", "(b) Second part."]


def test_one_mention_per_sentence_with_all_terms_marked():
    (m,) = FINDER.find([prov("The Director shall study artificial intelligence (AI) risks.")])
    assert m["matched_terms"] == ["AI", "artificial intelligence"]
    assert "[[artificial intelligence]] ([[AI]])" in m["snippet"]


def test_window_does_not_cross_sections():
    ms = FINDER.find([
        prov("Alpha. Beta. The Secretary shall deploy AI tools.", section="Sec. 3"),
        prov("The Secretary shall not use facial recognition.", section="Sec. 4"),
    ])
    (m,) = ms
    assert "facial recognition" not in m["snippet"]
    assert m["snippet"].startswith("Alpha.")


def test_classify_rules():
    assert classify(True, True, []) == ("operative", ["operative"])
    assert classify(False, False, ["definitional"]) == ("definitional", ["definitional"])
    assert classify(False, False, []) == ("other", ["other"])
    assert classify(True, True, ["list_mention"]) == ("competing_interpretations", ["operative", "list_mention"])
    assert classify(False, True, ["non_binding"]) == ("competing_interpretations", ["non_binding", NEARBY_OPERATIVE])
    assert classify(False, True, []) == ("competing_interpretations", ["other", NEARBY_OPERATIVE])


def test_operative_with_direction():
    (m,) = FINDER.find([prov("A developer shall not deploy an AI system for hiring.")])
    assert (m["classification"], m["direction"]) == ("operative", "restrictive")
    assert m["sentence_categories"]["restrictive"] == ["shall not"]


def test_definitional_by_cue_and_by_provision():
    (m,) = FINDER.find([prov("The term artificial intelligence has the meaning given in section 5002.")])
    assert m["classification"] == "definitional"
    (m,) = FINDER.find([prov("Artificial intelligence system.", defs=True)])
    assert m["classification"] == "definitional"


def test_non_binding_by_heading_and_window():
    (m,) = FINDER.find([prov("AI is transforming the economy.", heading="Findings")])
    assert m["classification"] == "non_binding"
    (m,) = FINDER.find([prov("It is the sense of Congress that AI matters.")])
    assert m["classification"] == "non_binding"


def test_list_mention_and_list_inside_operative_sentence():
    (m,) = FINDER.find([prov("Emerging technologies, such as quantum computing, artificial intelligence, and 5G, are growing.")])
    assert m["classification"] == "list_mention"
    (m,) = FINDER.find([prov("The Secretary shall invest in quantum computing, artificial intelligence, and biotechnology.")])
    assert m["classification"] == "competing_interpretations"
    assert m["readings"] == ["operative", "list_mention"] and m["review"]


def test_operative_only_in_nearby_sentence_is_competing():
    ms = FINDER.find([prov("The Secretary shall publish guidance. Such guidance concerns AI tools.")])
    (m,) = ms
    assert m["readings"] == ["other", NEARBY_OPERATIVE]


def test_tiers():
    assert tier([], False, 0.0, 0.2) == "no AI in latest text"
    assert tier(["operative"], True, 0.01, 0.2) == "core AI bill"
    assert tier(["operative"], False, 0.25, 0.2) == "core AI bill"
    assert tier(["operative", "definitional"], False, 0.01, 0.2) == "qualifying AI provision"
    assert tier(["definitional", "list_mention", "other"], True, 0.5, 0.2) == "passing mention"
    assert tier(["competing_interpretations", "definitional"], False, 0.1, 0.2) == "needs review"


def test_table_of_contents_is_skipped():
    toc = prov("Sec. 1. Short title. Sec. 2. Prohibition on use of artificial intelligence.",
               section="Sec. 2", heading="Table of contents")
    assert FINDER.find([toc]) == []
