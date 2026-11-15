"""Rule-based router (provider "none").

- Request type from keywords in config/router.yaml ("compare", "versus", "trend", "over time");
  two or more bill numbers also mean a comparison.
- Bills: any loaded bill's label, spelled loosely ("H.R. 6266", "HR6266", "hr 6266").
- Jurisdictions: aliases, "which states", state names and unambiguous abbreviations from
  config/jurisdiction_names.yaml. Whether they're loaded is decided later, from the data.
- Subject: AAA codes typed in the question (H05, cluster letters are not guessed), subject words
  from config/router.yaml, and search-vocabulary concepts. "AI" itself and its "Same as"
  synonyms are not a subject: every loaded bill is about AI.
- Semantic topics (local embeddings, when the index is built): the question's subject words are
  matched to topic labels, synonyms and definitions. A strong match adds up to 3 codes; a weak
  one asks which of the top 3 topics was meant ("choices").
- Landscape: "landscape", "summarize", "what's happening"...; with "overall" (or no subject at
  all) it covers everything loaded, or asks first. A place named with no subject ("Colorado
  landscape", "What is Hawaii proposing on AI?") is that place's overall landscape.
A missing slot is left empty; answer.ask fills a stated default or asks one follow-up question.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from navigator.slice import timeframe
from navigator.slice.semantic import words

ROOT = Path(__file__).resolve().parents[1]
CODE = re.compile(r"\b(?:[A-K]\d{2}|W0[1-4])\b")
# Any federal bill or resolution number, loaded or not ("H.R. 99999", "S 12", "H.Res. 5").
ANY_BILL = re.compile(r"(?<![\w.])(H\.?\s?R\.?|S\.?|H\.?\s?Res\.?|S\.?\s?Res\.?|H\.?\s?J\.?\s?Res\.?|S\.?\s?J\.?\s?Res\.?)\s?(\d{1,5})\b", re.IGNORECASE)


@lru_cache(maxsize=None)
def rules() -> dict:
    return yaml.safe_load((ROOT / "config" / "router.yaml").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def names() -> dict:
    return yaml.safe_load((ROOT / "config" / "jurisdiction_names.yaml").read_text(encoding="utf-8"))


def _phrase(words: str) -> re.Pattern:
    toks = [re.escape(t) for t in words.split()]
    return re.compile(r"(?<![\w.])" + r"\s+".join(toks) + r"(?![\w])", re.IGNORECASE)


def _has_any(text: str, phrases) -> list[str]:
    return [p for p in phrases if _phrase(p).search(text)]


def _bill_pattern(label: str) -> re.Pattern:
    parts = re.findall(r"[A-Za-z]+|\d+", label)  # "H.R. 6266" -> H, R, 6266
    # Separators may be spaces, dots or hyphens ("PR 26-0078"); a hyphen alone never joins two numbers
    # the label keeps apart, since the parts must still appear in order.
    return re.compile(r"(?<![\w.])" + r"[\s.\-]*".join(map(re.escape, parts)) + r"(?!\d)", re.IGNORECASE)


def bills_in(question: str, labels) -> list[str]:
    found = [(m.start(), l) for l in labels if (m := _bill_pattern(l).search(question))]
    return [l for _, l in sorted(found)]


def jurisdictions_in(question: str, cfg: dict, ambiguous) -> list[str]:
    found = []
    for code, aliases in cfg["aliases"].items():
        for a in aliases:
            # Two-letter aliases ("us") only in capitals, so "tell us" isn't the United States.
            if (len(a) <= 2 and re.search(rf"\b{re.escape(a.upper())}\b", question)) or \
                    (len(a) > 2 and _phrase(a).search(question)):
                found.append(a)
    found += _has_any(question, cfg["any_state"])
    for code, name in cfg["states"].items():
        abbr = code.split("-", 1)[1]
        if _phrase(name).search(question) or (abbr not in ambiguous and re.search(rf"\b{abbr}\b", question)):
            found.append(name)
    found = list(dict.fromkeys(found))

    def spans(name: str) -> list[tuple[int, int]]:
        return [m.span() for m in _phrase(name).finditer(question)]

    # "West Virginia" also contains "Virginia": drop a name whose every mention sits inside a longer
    # name that was found (unless it was also named by its abbreviation, "VA").
    def inside(name: str) -> bool:
        own = spans(name)
        longer = [s for other in found if other != name and len(other) > len(name) for s in spans(other)]
        return bool(own) and all(any(a <= s and e <= b for a, b in longer) for s, e in own)

    by_name = {n: c.split("-", 1)[1] for c, n in cfg["states"].items()}
    return [n for n in found if not (inside(n) and not (by_name.get(n) and re.search(rf"\b{by_name[n]}\b", question)))]


def route(question: str, state) -> dict:
    r = rules()
    today = getattr(state, "today", None) or date.today()
    window = timeframe.parse_window(question, today)
    labels = [b["bill"] for b in state.bills]
    bills = bills_in(question, labels)
    unknown = [f"{m.group(1).upper().replace(' ', '')} {m.group(2)}" for m in ANY_BILL.finditer(question)
               if not bills_in(m.group(0), labels)]
    if _has_any(question, r["request_types"].get("companions", [])):
        kind = "companions"  # "Are there House and Senate versions of the same bill?"
    elif _has_any(question, r["request_types"]["comparison"]) or len(bills) >= 2:
        kind = "comparison"
    elif _has_any(question, r["request_types"]["trend"]):
        kind = "trend"
    elif len(bills) == 1:  # "Summarize H.R. 9715", "What does S. 3193 do?": that bill's profile
        kind = "bill"
    elif window is not None or _has_any(question, r["request_types"].get("recent", [])):
        kind = "recent"  # "What's new this week?", "Which AI bills moved since October 1?"
    elif _has_any(question, r["request_types"]["landscape"]):
        kind = "landscape"
    else:
        kind = "lookup"

    codes = list(dict.fromkeys(CODE.findall(question)))
    subject_words = []
    for rule in r["subjects"]:
        if hit := _has_any(question, rule["words"]):
            subject_words += hit
            codes += [c for c in rule["codes"] if c not in codes]
    keywords = sorted({m.text for m in state.matcher._raw(question) if m.relation != "Same as"})
    status = "enacted" if _has_any(question, r["enacted"]) else "any"
    places = jurisdictions_in(question, names(), set(r["ambiguous_abbreviations"]))
    asked = _phrase(window.matched).sub(" ", question) if window else question  # time words aren't the subject
    text = subject_text(asked, places, bills)
    for rule in r.get("expand", []):  # "screen job applicants" is about hiring: say so for topic matching
        if _has_any(question, rule["words"]) and rule["add"] not in text.split():
            text = f"{text} {rule['add']}".strip()
    out = {"type": kind, "subject": " ".join(subject_words + keywords) or text, "subject_text": text,
           "subject_shown": subject_text(asked, places, bills, fold=False),
           "codes": codes, "keywords": keywords, "jurisdictions": places, "bills": bills, "status": status,
           "window": window.as_dict() if window else "", "missing": "", "topics": [], "choices": [],
           "unknown_bills": unknown,
           "overall": kind == "landscape" and bool(_has_any(question, r["overall"]))}
    # "Compare testing in Colorado and California": two places and no bills compares the places.
    out["compare_places"] = place_compare = kind == "comparison" and not bills and len(places) >= 2
    sem = getattr(state, "semantic", None)
    if sem is not None and text and not codes and (kind not in ("comparison", "bill", "companions") or place_compare):
        top = sem.topics_for(text)
        out["topics"] = [{"code": c, "score": round(s, 3)} for c, s in top]
        if top and top[0][1] >= sem.t.topic_strong:
            out["codes"] = codes = [c for c, s in top if s >= top[0][1] - sem.t.topic_margin][:3]
        elif top and not keywords:
            out["choices"] = [c for c, _ in top]
            out["missing"] = "Which of these topics do you mean?"
    if place_compare:  # never a topic menu: each place's matches (or its whole landscape) are the answer
        out["choices"], out["missing"] = [], ""
    if unknown and not bills and not codes and not keywords:
        n_fed = sum(1 for b in state.bills if b.get("jurisdiction", "US-federal") == "US-federal")  # federal numbers
        out["missing"] = (f"{', '.join(unknown)} isn't among the {n_fed} loaded federal bills. "
                          "Try a topic instead, or a loaded bill such as H.R. 9715.")
        out["choices"] = []
        return out
    if places and not bills and not codes and not keywords and kind in ("lookup", "landscape") \
            and (not text or out["choices"]):
        # A place and no subject (or only words too vague to match a topic): everything that place has.
        out.update(type="landscape", overall=True, missing="", choices=[])
        return out
    if kind == "landscape" and not text and not codes and not keywords and not out["overall"]:
        out["missing"] = "Summarize what? Pick a topic, or get the overall landscape."
        out["choices"] = ["*"]  # answer.ask adds the most common topics
    elif (kind in ("lookup", "trend", "landscape") and not codes and not keywords and not out["missing"]
          and not out["overall"] and not (sem is not None and text)):
        out["missing"] = ("Which topic should I look for? For example: deepfakes, hiring, data privacy, "
                          "or arbitration.")
    return out


def subject_text(question: str, places: list[str], bills: list[str], fold: bool = True) -> str:
    """The question's subject words: request words, places, bill numbers and "AI" removed."""
    q = question
    for p in places + bills:
        q = _phrase(p).sub(" ", q)
    q = CODE.sub(" ", q)
    r = rules()
    for phrase in (r["request_types"]["landscape"] + r["request_types"].get("recent", []) + r["overall"]
                   + r["request_types"]["comparison"]):  # "compare" is the request, not the subject
        q = _phrase(phrase).sub(" ", q)
    return " ".join(words(q, fold))
