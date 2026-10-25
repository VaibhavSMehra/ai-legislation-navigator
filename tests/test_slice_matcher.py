"""Signal-aware matcher: false-positive rules from section 9 of the AI Search Vocabulary,
plus the signal rules (Strong alone; Moderate needs a second term; Context/Watch never alone).

Written before the matcher, as the spec asks. Uses data/vocabulary.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from navigator.slice.matcher import Matcher

VOCAB = Path(__file__).resolve().parents[1] / "data" / "vocabulary.md"
pytestmark = pytest.mark.skipif(not VOCAB.exists(), reason="data/vocabulary.md not generated")


@pytest.fixture(scope="module")
def m():
    return Matcher.from_markdown(VOCAB)


def flags(m, text, bill_text=None):
    return m.match(text, bill_text=bill_text if bill_text is not None else text).flags


def counted(m, text, bill_text=None):
    r = m.match(text, bill_text=bill_text if bill_text is not None else text)
    return sorted({x.variant.lower() for x in r.matches if x.counted})


# --- Section 9 false positives -------------------------------------------------------

def test_ai_inside_other_words_never_matches(m):
    for t in ("The AID program", "AIDS research", "MAIL delivery", "FAIR housing", "SAID the clerk"):
        assert m.match(t, bill_text=t).matches == [], t


def test_ai_is_case_sensitive(m):
    assert not flags(m, "the ai said hello")


def test_ai_abbreviation_needs_artificial_intelligence_elsewhere_in_the_bill(m):
    sec = "The Secretary shall expand the AI program for dairy cattle."
    assert not flags(m, sec, bill_text=sec + " Funds for artificial insemination of livestock.")
    assert flags(m, sec, bill_text=sec + " The term artificial intelligence has the meaning given in 15 U.S.C. 9401(3).")


def test_ai_an_is_not_ai(m):
    assert not flags(m, "American Indian/Alaska Native (AI/AN) children", bill_text="artificial intelligence")


def test_ml_and_llm_need_model_or_system_beside_them(m):
    assert not flags(m, "dilute with 5 ML of saline")
    assert not flags(m, "holds an LLM from an accredited law school")
    assert flags(m, "the provider of an ML model shall")
    assert flags(m, "an LLM system deployed by the agency")


def test_algorithm_and_automated_are_context_only(m):
    assert not flags(m, "the dosing algorithm in the label")
    assert not flags(m, "automated phone systems and automatic renewal")
    assert "algorithm" in counted(m, "an algorithm trained using machine learning")


def test_model_learning_training_alone_never_count(m):
    for t in ("model legislation for States", "students with a learning disability", "officer training programs",
              "the 2027 model year"):
        assert not flags(m, t), t


def test_agent_needs_ai_software_or_autonomous_beside_it(m):
    assert not flags(m, "a licensed insurance agent or real estate agent")
    assert flags(m, "an AI agent acting for the consumer", bill_text="artificial intelligence")
    assert flags(m, "an autonomous agent that executes purchases")


def test_inference_needs_a_model_term(m):
    assert not flags(m, "the court may draw an adverse inference")


def test_synthetic_needs_media_content_image_voice_or_video(m):
    assert not flags(m, "synthetic cannabinoids and synthetic turf")
    assert flags(m, "distribution of synthetic media depicting a candidate")


def test_bot_is_whole_word_only(m):
    assert m.match("bottle deposits and botanical gardens", bill_text="").matches == []


def test_smart_and_intelligent_are_context_only(m):
    assert not flags(m, "smart meters and intelligent transportation systems")


def test_neural_needs_network(m):
    assert not flags(m, "neural tube defects")
    assert not flags(m, "protection of neural data")  # Watch: never counts alone
    assert flags(m, "a neural network trained on images")


def test_deep_only_deep_learning_and_deepfake(m):
    assert not flags(m, "deep sea mining in the deep end")
    assert flags(m, "deep learning systems")
    assert flags(m, "a deepfake of a candidate")


def test_transformer_needs_model(m):
    assert not flags(m, "replacement of a utility transformer")


def test_recognition_needs_facial_voice_or_image(m):
    assert not flags(m, "union recognition and recognition awards")
    assert flags(m, "use of facial recognition technology by police")


# --- Signal rules --------------------------------------------------------------------

def test_strong_flags_alone(m):
    r = m.match("Each developer of a frontier model shall publish a safety protocol.", bill_text="")
    assert r.flags and any(x.signal == "Strong" and x.counted for x in r.matches)


def test_moderate_needs_a_second_term(m):
    assert not flags(m, "an image that was digitally altered")
    assert flags(m, "a deepfake that was digitally altered")


def test_context_never_counts_alone(m):
    assert not flags(m, "emerging technology grants")
    r = m.match("emerging technology including machine learning", bill_text="")
    assert r.flags and "emerging technology" in counted(m, "emerging technology including machine learning", "")


def test_variants_tolerate_hyphens_case_and_plurals(m):
    for t in ("Artificial-Intelligence tools", "AI-enabled devices", "two deepfakes", "large language models"):
        assert flags(m, t, bill_text="artificial intelligence"), t
