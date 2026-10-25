"""Rule-based router (provider "none").

- Request type from keywords in config/router.yaml ("compare", "versus", "trend", "over time");
  two or more bill numbers also mean a comparison.
- Bills: any loaded bill's label, spelled loosely ("H.R. 6266", "HR6266", "hr 6266").
- Jurisdictions: aliases, "which states", state names and unambiguous abbreviations from
  config/jurisdiction_names.yaml. Whether they're loaded is decided later, from the data.
- Subject: AAA codes typed in the question (H05, cluster letters are not guessed), subject words
  from config/router.yaml, and search-vocabulary concepts. "AI" itself and its "Same as"
  synonyms are not a subject: every loaded bill is about AI.
A missing slot is left empty; answer.ask fills a stated default or asks one follow-up question.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CODE = re.compile(r"\b(?:[A-K]\d{2}|W0[1-4])\b")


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
    return re.compile(r"(?<![\w.])" + r"[\s.]*".join(map(re.escape, parts)) + r"(?!\d)", re.IGNORECASE)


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
    return list(dict.fromkeys(found))


def route(question: str, state) -> dict:
    r = rules()
    labels = [b["bill"] for b in state.bills]
    bills = bills_in(question, labels)
    if _has_any(question, r["request_types"]["comparison"]) or len(bills) >= 2:
        kind = "comparison"
    elif _has_any(question, r["request_types"]["trend"]):
        kind = "trend"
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
    out = {"type": kind, "subject": " ".join(subject_words + keywords), "codes": codes, "keywords": keywords,
           "jurisdictions": jurisdictions_in(question, names(), set(r["ambiguous_abbreviations"])),
           "bills": bills, "status": status, "window": "", "missing": ""}
    if kind in ("lookup", "trend") and not codes and not keywords:
        out["missing"] = ("Which topic should I look for? Name an AAA code (for example H05) or a term "
                          "such as 'deepfakes' or 'arbitration'.")
    return out
