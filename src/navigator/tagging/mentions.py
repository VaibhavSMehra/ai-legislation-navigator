"""AI mentions in context: windows, TORF-style cues, and rule-based classification.

PRELIMINARY, RULE-BASED, UNCALIBRATED. Keyword rules, not legal analysis.

A mention is one sentence of a bill body containing at least one AI term match;
"artificial intelligence (AI)" in one sentence is one mention, not two. For each
mention we record the lexicon categories found (a) in its sentence and (b) in its
window: the sentence plus N sentences each side, never crossing a section.

Classification (all rules are evaluated, then):
  competing_interpretations
      - operative language in the same sentence as the AI term, plus a definitional,
        non-binding, or list reading; or
      - operative language elsewhere in the window but not in the AI term's sentence.
      Both readings are recorded and the mention is flagged for human review.
  operative       obligative/restrictive/generative/extinctive cue in the same sentence
  definitional    in a definitions provision, or a definitional cue ("means", "defined as",
                  "has the meaning") near the AI term
  non_binding     non-binding cue in the window, or findings/purpose/sense-of heading,
                  or a preamble clause
  list_mention    the AI term sits in a comma-separated clause naming 2+ other technologies
  other           none of the above

Sentences split only at periods (not at semicolons or dashes), so an obligation in a
list's lead-in ("The Secretary shall— (1) ...; (2) use artificial intelligence ...")
stays in the same sentence as the items it governs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from navigator.parse.keywords import Term, compile_pattern
from navigator.parse.provisions import Provision
from navigator.tagging.legal_effect import Lexicon

BINDING = ("obligative", "restrictive", "generative", "extinctive")
PASSIVE_ORDER = ("definitional", "non_binding", "list_mention")
NEARBY_OPERATIVE = "operative (nearby sentence)"

# Tokens that end with a period without ending a sentence.
_ABBREVIATIONS = {
    "sec", "secs", "no", "nos", "inc", "co", "corp", "ltd", "stat", "pub", "mr", "mrs", "ms",
    "dr", "jr", "sr", "st", "vs", "v", "al", "seq", "art", "cl", "ch", "subch", "pt", "par",
}
_CANDIDATE_END = re.compile(r"\.\s+(?=[A-Z(\"“‘'])")
_INITIALISM = re.compile(r"(?:[A-Za-z]\.)*[A-Za-z]")  # U.S, e.g, i.e, U.S.C, single initials
_CLAUSE_BREAK = re.compile(r"[;:—–]")
_ENUMERATOR = re.compile(r"^\(\w{1,6}\)")  # "(1)", "(A)", "(iii)", "(aa)"
_NAME_TOKEN = r"(?:[A-Z][\w'’.&-]*|of|and|for|the|on|in|to)"
_CONNECTORS = {"of", "and", "for", "the", "on", "in", "to"}


def sentence_spans(text: str, start: int = 0, end: int | None = None) -> list[tuple[int, int]]:
    """Sentence spans of text[start:end], splitting only at periods that end sentences."""
    end = len(text) if end is None else end
    spans, s = [], start
    for m in _CANDIDATE_END.finditer(text, start, end):
        token = text[max(s, m.start() - 20):m.start()].split()
        token = token[-1].lstrip("(\"“‘'") if token else ""
        if token.lower() in _ABBREVIATIONS or _INITIALISM.fullmatch(token):
            continue
        spans.append((s, m.start() + 1))
        s = m.end()
    if text[s:end].strip():
        spans.append((s, end))
    return spans


@dataclass
class Section:
    """A section's provisions joined into one text, so windows can cross subsections but not sections."""

    label: str
    heading: str
    text: str = ""
    provisions: list[tuple[int, int, Provision]] = field(default_factory=list)  # (start, end, provision)
    sentences: list[tuple[int, int]] = field(default_factory=list)

    def provision_at(self, pos: int) -> Provision:
        for s, e, p in self.provisions:
            if s <= pos <= e:
                return p
        return self.provisions[-1][2]


def group_sections(provs: list[Provision]) -> list[Section]:
    """Group consecutive provisions by section. Provision ends are always sentence breaks."""
    sections: list[Section] = []
    for p in provs:
        if not sections or sections[-1].label != p.section_label:
            sections.append(Section(p.section_label, p.heading))
        sec = sections[-1]
        start = len(sec.text) + (1 if sec.text else 0)
        sec.text = f"{sec.text} {p.body_text}" if sec.text else p.body_text
        sec.provisions.append((start, len(sec.text), p))
        sec.sentences.extend(sentence_spans(sec.text, start, len(sec.text)))
    return sections


def classify(op_sentence: bool, op_window: bool, passive: list[str]) -> tuple[str, list[str]]:
    """Return (classification, readings). `passive` holds the non-operative readings that apply."""
    if op_sentence and passive:
        return "competing_interpretations", ["operative", *passive]
    if op_window and not op_sentence:
        return "competing_interpretations", [passive[0] if passive else "other", NEARBY_OPERATIVE]
    if op_sentence:
        return "operative", ["operative"]
    if passive:
        return passive[0], passive
    return "other", ["other"]


def direction(sentence_cats: dict[str, list[str]], sentence: str, lexicon: Lexicon) -> str:
    """Direction from the AI term's own sentence (same rules as the provision tagger)."""
    if sentence_cats.get("restrictive") or sentence_cats.get("extinctive"):
        return "restrictive"
    if sentence_cats.get("obligative") and not sentence_cats.get("generative") and lexicon.has_study_cue(sentence):
        return "studies"
    if sentence_cats.get("generative"):
        return "enabling"
    return "other"


def _categories(lexicon: Lexicon, text: str) -> dict[str, list[str]]:
    out: dict[str, set[str]] = {}
    for m in lexicon.find(text):
        out.setdefault(m.category, set()).add(m.word)
    return {c: sorted(ws) for c, ws in sorted(out.items())}


class MentionFinder:
    """Finds and classifies AI mentions in a bill's provisions."""

    def __init__(self, ai_terms: list[Term], lexicon: Lexicon, rules: dict) -> None:
        self.ai_terms = ai_terms
        self.lexicon = lexicon
        w = rules["window"]
        self.n_side, self.max_chars, self.chars_side = w["sentences_each_side"], w["max_chars"], w["chars_each_side"]
        self.def_cue = re.compile("|".join(compile_pattern(p) for p in rules["definitional_cues"]), re.IGNORECASE)
        self.def_distance = rules["definitional_distance"]
        self.nb_heading = re.compile("|".join(compile_pattern(p) for p in rules["non_binding_headings"]), re.IGNORECASE)
        self.tech = re.compile("|".join(compile_pattern(p) for p in rules["technology_terms"]), re.IGNORECASE)
        self.list_min = rules["list_min_other_terms"]
        skip = rules.get("skip_section_headings") or []
        self.skip_heading = re.compile("|".join(compile_pattern(p) for p in skip), re.IGNORECASE) if skip else None
        # Options used by the widened units (all off by default, so the demo output is unchanged):
        self.binding = tuple(rules.get("binding_categories") or BINDING)
        self.lead_in = bool(rules.get("lead_in_carry"))
        self.name_words = {w.lower() for w in rules.get("name_words") or []}

    def is_name_only(self, text: str, start: int, end: int) -> bool:
        """True if the AI term at text[start:end] sits inside a capitalized proper name ending in a
        name word, e.g. "National Artificial Intelligence Initiative Act of 2020", "AI Horizon Fund"."""
        if not self.name_words:
            return False
        lo, hi = max(0, start - 120), min(len(text), end + 120)
        for m in re.finditer(rf"{_NAME_TOKEN}(?:\s+{_NAME_TOKEN})*", text[lo:hi]):
            s, e = lo + m.start(), lo + m.end()
            if not (s <= start and end <= e):
                continue
            tail = [w.strip(".,;:'’") for w in text[end:e].split()]  # words after the term in the run
            while tail and tail[-1].lower() in _CONNECTORS:
                tail.pop()
            return any(w.lower() in self.name_words for w in tail)
        return False

    def ai_matches(self, text: str, start: int = 0, end: int | None = None,
                   terms: list[Term] | None = None) -> list[tuple[int, int, str]]:
        chunk = text[start:end]
        terms = self.ai_terms if terms is None else terms
        found = sorted((start + m.start(), start + m.end(), t.term) for t in terms for m in t.finditer(chunk))
        merged: list[tuple[int, int, str]] = []
        for s, e, term in found:  # drop matches nested inside an earlier one
            if merged and s < merged[-1][1]:
                continue
            merged.append((s, e, term))
        return merged

    def _list_terms(self, sentence: str, ai_local: list[tuple[int, int, str]]) -> list[str]:
        """Other technology terms in the comma-separated clause around an AI match."""
        for s, e, _ in ai_local:
            lo = max((m.end() for m in _CLAUSE_BREAK.finditer(sentence, 0, s)), default=0)
            nxt = _CLAUSE_BREAK.search(sentence, e)
            clause = sentence[lo:nxt.start() if nxt else len(sentence)]
            if "," not in clause:
                continue
            terms = sorted({m.group(0).lower() for m in self.tech.finditer(clause)})
            if len(terms) >= self.list_min:
                return terms
        return []

    def find(self, provs: list[Provision], extra_terms: list[Term] | None = None) -> list[dict]:
        """Mentions in document order. `extra_terms` adds per-bill terms (AI-defined terms).

        With name detection on, a sentence whose AI matches all sit inside proper names comes
        back classified "name_only", so callers can count what was excluded.
        """
        out = []
        terms = self.ai_terms + list(extra_terms or [])
        # section_index identifies the section even when bills reuse a label (two "Sec. 101"s).
        for idx, sec in enumerate(group_sections(provs)):
            if self.skip_heading and self.skip_heading.search(sec.heading):
                continue
            spans = sec.sentences
            for i, (s0, s1) in enumerate(spans):
                matches = self.ai_matches(sec.text, s0, s1, terms)
                if not matches:
                    continue
                if self.name_words and all(self.is_name_only(sec.text, s, e) for s, e, _ in matches):
                    out.append(self._name_only(sec, i, matches))
                else:
                    out.append(self._mention(sec, spans, i, matches))
                out[-1]["section_index"] = idx
        return out

    def _name_only(self, sec: Section, i: int, matches) -> dict:
        s0, s1 = sec.sentences[i]
        return {
            "section": sec.label, "section_heading": sec.heading,
            "provision": sec.provision_at(matches[0][0]).label,
            "matched_terms": sorted({t for _, _, t in matches}), "classification": "name_only",
            "readings": ["name_only"], "evidence": {}, "review": False, "direction": "",
            "sentence_categories": {}, "window_categories": {}, "via_lead_in": False,
            "snippet": sec.text[s0:s1].strip()[:600], "same_sentence_conflict": False, "nb_strong": False,
            "spans": list(matches),
        }

    def _lead_in_categories(self, sec: Section, spans, i: int) -> dict[str, list[str]] | None:
        """Binding categories of the lead-in governing a numbered item, if sentence i is one.

        Items such as "(2) The use of artificial intelligence." often end with periods, which splits
        them from "The report shall include the following:". Walk back over earlier items to the
        lead-in (a sentence with a colon or dash) and use its binding wording.
        """
        s0, s1 = spans[i]
        if not _ENUMERATOR.match(sec.text[s0:s1]):
            return None
        for j in range(i - 1, max(-1, i - 40), -1):
            sj = sec.text[spans[j][0]:spans[j][1]]
            cats = _categories(self.lexicon, sj)
            if any(c in cats for c in self.binding) and (":" in sj or "—" in sj):
                return cats
            if not _ENUMERATOR.match(sj):
                return None
        return None

    def _mention(self, sec: Section, spans, i: int, matches) -> dict:
        s0, s1 = spans[i]
        sentence = sec.text[s0:s1]
        prov = sec.provision_at(matches[0][0])

        # Window: N sentences each side within the section; long windows fall back to chars.
        lo, hi = spans[max(0, i - self.n_side)][0], spans[min(len(spans) - 1, i + self.n_side)][1]
        if hi - lo > self.max_chars:
            lo = max(lo, matches[0][0] - self.chars_side)
            hi = min(hi, matches[-1][1] + self.chars_side)
        window = sec.text[lo:hi]

        sent_cats = _categories(self.lexicon, sentence)
        win_cats = _categories(self.lexicon, window)
        op_sentence = any(c in sent_cats for c in self.binding)
        op_window = any(c in win_cats for c in self.binding)
        via_lead_in = False
        if not op_sentence and self.lead_in:
            lead = self._lead_in_categories(sec, spans, i)
            if lead:
                via_lead_in = op_sentence = True
                for c, ws in lead.items():
                    sent_cats[c] = sorted(set(sent_cats.get(c, [])) | set(ws))

        evidence: dict[str, str] = {}
        if op_sentence:
            where = "lead-in has: " if via_lead_in else "sentence has: "
            evidence["operative"] = where + ", ".join(w for c in self.binding for w in sent_cats.get(c, []))
        elif op_window:
            evidence[NEARBY_OPERATIVE] = "window has: " + ", ".join(w for c in self.binding for w in win_cats.get(c, []))

        local = [(s - s0, e - s0, t) for s, e, t in matches]
        near_def = [m.group(0) for m in self.def_cue.finditer(sentence)
                    if any(abs(m.start() - s) <= self.def_distance or abs(m.start() - e) <= self.def_distance
                           for s, e, _ in local)]
        if prov.definitions or near_def:
            evidence["definitional"] = "definitions provision" if prov.definitions else f"near: {near_def[0]}"

        heading_hit = self.nb_heading.search(prov.context)
        if win_cats.get("non_binding") or heading_hit or prov.kind == "whereas":
            evidence["non_binding"] = (
                "preamble clause" if prov.kind == "whereas"
                else f"heading: {heading_hit.group(0)}" if heading_hit
                else "window has: " + ", ".join(win_cats["non_binding"])
            )

        listed = self._list_terms(sentence, local)
        if listed:
            evidence["list_mention"] = "listed with: " + ", ".join(listed)

        passive = [r for r in PASSIVE_ORDER if r in evidence]
        cls, readings = classify(op_sentence, op_window, passive)

        snippet = sec.text[lo:hi]
        for s, e, _ in reversed(matches):  # wrap the mention's own matches in [[ ]]
            snippet = snippet[: s - lo] + "[[" + snippet[s - lo:e - lo] + "]]" + snippet[e - lo:]
        clipped_left = lo > spans[max(0, i - self.n_side)][0]
        clipped_right = hi < spans[min(len(spans) - 1, i + self.n_side)][1]

        return {
            "section": sec.label,
            "section_heading": sec.heading,
            "provision": prov.label,
            "matched_terms": sorted({t for _, _, t in matches}),
            "classification": cls,
            "readings": readings,
            "evidence": {r: evidence.get(r, "") for r in readings if r != "other"},
            "review": cls == "competing_interpretations",
            "direction": direction(sent_cats, sentence, self.lexicon) if op_sentence else "",
            "sentence_categories": sent_cats,
            "window_categories": win_cats,
            "snippet": ("…" if clipped_left else "") + snippet.strip() + ("…" if clipped_right else ""),
            "same_sentence_conflict": cls == "competing_interpretations" and op_sentence,
            "via_lead_in": via_lead_in,
            "spans": list(matches),
            "nb_strong": bool(heading_hit or prov.kind == "whereas"
                              or set(win_cats.get("non_binding", [])) - {"should"}),
        }


def tier(classes: list[str], title_has_ai: bool, ai_share: float, core_share: float) -> str:
    """Preliminary bill tier from its mention classes (first rule that applies)."""
    if not classes:
        return "no AI in latest text"
    has_operative = "operative" in classes
    if has_operative and (title_has_ai or ai_share >= core_share):
        return "core AI bill"
    if has_operative:
        return "qualifying AI provision"
    if "competing_interpretations" not in classes:
        return "passing mention"
    return "needs review"
