"""Competing interpretations (TORF Methods 2.4-2.6, Algorithm 1).

Indeterminacy sources detected per sentence (each a dimension with admissible choices):
  scope        an operator over coordinated actions ("shall not X and Y"): it reaches every action
               (the parse) or only the first. A trailing qualifier after a list ("..., subject to
               (b)"): it limits the last item or every item.
  lexical      a context-sensitive operator with more than one admissible constant ("subject to"
               as a limit vs a condition precedent; "will" as a duty vs a prediction).
  threshold    a near-neutral sentence (|TI| < neutral band) whose saturation is strong
               (|S| >= priority): read on its own vs read in its context. Used only when the
               sentence has no other source. A TI within epsilon of a zone boundary is noted, not
               branched: it changes no tonal contribution.
  structural   more than one parse above a confidence threshold. NOT DETECTED: the parser returns
               one best parse. The audit log says so.

Only choices that change a tonal contribution are branched (Methods 2.5 (i)). The set is the
Cartesian product of the dimensions; readings whose TI differ by less than epsilon are merged; the
rest are ranked (by confidence weight, the product of the choices' weights, unless rank_by is
"tonal") and capped at coverage_cap, with a note when readings were pruned.

  D  the spread of TI across readings      M  1 if two readings fall on opposite sides of the
  R  how many later sentences of the         neutral band (generative vs restrictive)
     provision the choice still moves by >= epsilon

D >= theta or M = 1: surfaced, unresolved, for a person (the system may not auto-select).
Otherwise collapsed to the highest-confidence reading, alternatives kept as an annotation.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from navigator.torf import score as S
from navigator.torf.constants import Constants
from navigator.torf.trees import Node, Sentence


@dataclass
class Option:
    text: str
    weight: float
    apply: dict = field(default_factory=dict)  # Reading fields to set
    parsed: bool = False


@dataclass
class Dimension:
    source: str  # scope | lexical | threshold
    about: str   # what the choice is about, quoted from the text
    options: list[Option]


def _q(text: str, limit: int = 60) -> str:
    text = " ".join(text.split())
    return f"“{text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + ' …'}”"


def _conjuncts(node: Node) -> list[Node] | None:
    """Children of a coordinated phrase (two or more same-type phrases joined by a CC)."""
    kids = [c for c in node.children if c.label not in {",", ":", "CC", ".", "-LRB-", "-RRB-"}]
    if any(c.label == "CC" for c in node.children) and len(kids) >= 2 and len({k.label for k in kids}) == 1:
        return kids
    return None


def _vp_chain(node: Node):
    """VPs reachable from an operator's VP through VPs only (not into a "to ..." or "that ..." clause)."""
    for c in node.children:
        if c.label == "VP":
            yield c
            yield from _vp_chain(c)


def dimensions(sent: Sentence, text: str, ops, contribs, C: Constants) -> list[Dimension]:
    dims: list[Dimension] = []
    by_word = {c.start: c for c in contribs}
    # Scope: an operator over coordinated actions.
    for op in ops:
        for vp in _vp_chain(op.scope_node):
            conj = _conjuncts(vp)
            if not conj:
                continue
            later = {c.id for k in conj[1:] for c in contribs
                     if k.start <= c.start < k.end and c.operator == op.id}
            if later:
                first, rest = sent.span_text(text, conj[0].start, conj[0].end), [
                    sent.span_text(text, k.start, k.end) for k in conj[1:]]
                about = f"what {_q(op.phrase)} reaches"
                pw, aw = C.scope_weights
                dims.append(Dimension("scope", about, [
                    Option(f"{_q(op.phrase)} reaches every listed action ({_q(first, 40)} and "
                           f"{', '.join(_q(r, 40) for r in rest)})", pw, parsed=True),
                    Option(f"{_q(op.phrase)} reaches only {_q(first, 40)}; {', '.join(_q(r, 40) for r in rest)} "
                           f"stands outside it", aw, {"outside": {op.id: later}})]))
            break  # the outermost coordination under an operator
    # Scope: a qualifier after a list.
    for c in (c for c in contribs if c.kind == "qualifier"):
        pre = sent.preterminal(c.start)
        n_items, parsed_every = None, None
        for anc in (pre.ancestors() if pre is not None else ()):
            conj = _conjuncts(anc)
            if conj and conj[-1].start <= c.start < conj[-1].end:
                n_items, parsed_every = len(conj), False  # parser put it inside the last item
                break
            left = [k for k in anc.children if k.end <= c.start and k.label not in {",", ":"}]
            if left and (conj := _conjuncts(left[-1])):
                n_items, parsed_every = len(conj), True  # parser hung it after the whole list
                break
            if anc.label.startswith("S"):
                break
        if n_items:
            lw, ew = C.qualifier_weights
            q = _q(sent.span_text(text, c.start, c.end))
            dims.append(Dimension("scope", f"what {q} limits", [
                Option(f"{q} limits only the last listed item", lw, {"times": {c.id: 1}}, parsed=not parsed_every),
                Option(f"{q} limits each of the {n_items} listed items", ew, {"times": {c.id: n_items}},
                       parsed=parsed_every)]))
    # Lexical: context-sensitive qualifiers (beta choices) and operators (iota choices).
    for c in (c for c in contribs if c.kind == "qualifier"):
        choices = sorted(C.context_sensitive[c.lemma], key=lambda x: -x.weight)
        q = _q(sent.span_text(text, c.start, c.end))
        dims.append(Dimension("lexical", f"how to read {q}", [
            Option(f"{q} read as {x.reading}", x.weight, {"beta": {c.id: float(x.beta)}}, parsed=k == 0)
            for k, x in enumerate(choices)]))
    for op in ops:
        choices = C.context_sensitive.get(op.phrase)
        governed = any(c.operator == op.id for c in contribs)
        if choices and governed and all(x.iota is not None for x in choices):
            choices = sorted(choices, key=lambda x: -x.weight)
            dims.append(Dimension("lexical", f"how to read {_q(op.phrase)}", [
                Option(f"{_q(op.phrase)} read as {x.reading}", x.weight, {"iota": {op.id: float(x.iota)}}, parsed=k == 0)
                for k, x in enumerate(choices)]))
    del by_word
    return dims


def _reading(options: list[Option]) -> S.Reading:
    r = S.Reading()
    for o in options:
        for k, v in o.apply.items():
            for key, val in v.items():
                getattr(r, k)[key] = val
    return r


def _side_word(ti: float) -> str:
    return "restrictive" if ti < 0 else "generative"


def interpretation_set(k: int, sent: Sentence, text: str, ops, contribs, dims: list[Dimension], C: Constants,
                       ti: float, sat_in: float, later: list[float]) -> dict | None:
    """The interpretation set of sentence k (None when the sentence has no indeterminacy).
    `sat_in` is the saturation entering the sentence; `later` the TI of the provision's later sentences."""
    if not dims:
        sat = round(ti + sat_in * C.decay, 4)
        # Near-neutral means scored near zero, not unscored: a sentence whose verbs are all outside
        # the dictionary ("may not procure or use") or a heading fragment has no tonal reading to weigh.
        definition = all(c.type == "Clarificative" for c in contribs)  # "X means ...": no context to take on
        if contribs and not definition and len(sent.words) >= 6 and abs(ti) < C.neutral_band and abs(sat) >= C.priority:
            word = _side_word(sat)
            readings = [{"text": "Read on its own, the sentence carries little legal force", "weight": 0.5,
                         "ti": ti, "sources": ["threshold"], "parsed": True},
                        {"text": f"Read with the sentences before it, it takes on their {word} force",
                         "weight": 0.5, "ti": sat, "sources": ["threshold"], "parsed": False}]
            return _finish(k, ["threshold"], readings, C, sat_in, later, about="how much context to read in",
                           merged=0, pruned=0)
        return None
    combos = []
    for opts in itertools.product(*[d.options for d in dims]):
        r = _reading(list(opts))
        w = 1.0
        for o in opts:
            w *= o.weight
        parts = [o.text for o in opts if not o.parsed] or [o.text for o in opts]
        combos.append({"text": "; ".join(parts), "weight": round(w, 4),
                       "ti": S.tonal_inference(sent, ops, contribs, C, r),
                       "sources": sorted({d.source for d, o in zip(dims, opts) if not o.parsed}) or
                       sorted({d.source for d in dims}),
                       "parsed": all(o.parsed for o in opts)})
    combos.sort(key=lambda x: (-x["weight"], not x["parsed"]))
    kept, merged = [], 0
    for c in combos:  # merge readings whose tonal outcome is within epsilon of one already kept
        if any(abs(c["ti"] - x["ti"]) < C.epsilon for x in kept):
            merged += 1
            continue
        kept.append(c)
    pruned = max(0, len(kept) - C.coverage_cap)
    kept = kept[:C.coverage_cap]
    if len(kept) < 2:
        return None  # every choice gives the same tonal outcome: nothing to branch (Methods 2.5 (i))
    about = "; ".join(d.about for d in dims)
    return _finish(k, sorted({d.source for d in dims}), kept, C, sat_in, later, about, merged, pruned)


def _finish(k, sources, readings, C: Constants, sat_in, later, about, merged, pruned) -> dict:
    tis = [r["ti"] for r in readings]
    d = round(max(tis) - min(tis), 4)
    m = {C.side(t) for t in tis} >= {1, -1}
    traces = [S.saturation([t] + later, C, sat_in) for t in tis]  # each reading carried forward
    reach = 0
    for i in range(1, len(later) + 1):
        if max(tr[i] for tr in traces) - min(tr[i] for tr in traces) >= C.epsilon:
            reach = i
    order = (sorted(readings, key=lambda r: -r["ti"]) if C.rank_by == "tonal" else readings)
    for n, r in enumerate(order, 1):
        r["label"] = f"I{n}"
        r["rank"] = n
        r["zone"] = C.zone(r["ti"])
        r["weight"] = round(r["weight"], 4)
    surfaced = d >= C.theta or m
    return {"sentence": k, "sources": sources, "about": about, "readings": order, "D": d, "M": bool(m), "R": reach,
            "surfaced": surfaced, "merged": merged, "pruned": pruned,
            "collapsed_to": None if surfaced else max(order, key=lambda r: r["weight"])["label"]}


def analyze(text: str, sentences: list[Sentence], C: Constants, s0: float = 0.0) -> dict:
    """TORF over one provision: per-sentence scores, saturation, zones and interpretation sets."""
    parts = []
    for sent in sentences:
        ops = S.operators(sent, C)
        contribs = S.contributions(sent, ops, C)
        parts.append((sent, ops, contribs, S.tonal_inference(sent, ops, contribs, C)))
    tis = [p[3] for p in parts]
    sats = S.saturation(tis, C, s0)
    out_sents, sets = [], []
    for k, (sent, ops, contribs, ti) in enumerate(parts):
        sat_in = sats[k - 1] if k else s0
        rows = S.scored(sent, ops, contribs, C)
        near = bool(contribs) and any(abs(ti - b) < C.epsilon for _, lo, hi in C.zones for b in (lo, hi)
                                      if abs(b) != float("inf"))
        out_sents.append({
            "k": k, "start": sent.start, "end": sent.end, "ti": ti, "saturation": sats[k], "zone": C.zone(ti),
            "priority": abs(ti) >= C.priority, "context_flag": bool(contribs) and abs(ti) < C.neutral_band and abs(sats[k]) >= C.priority,
            "near_boundary": near,
            "operators": [{"phrase": o.phrase, "applied": o.applied, "iota": o.iota,
                           "start": sent.words[o.start].start, "end": sent.words[o.end - 1].end} for o in ops],
            "contributions": [{**x, "text": sent.span_text(text, x["start"], x["end"]),
                               "start": sent.words[x["start"]].start, "end": sent.words[x["end"] - 1].end}
                              for x in rows]})
        dims = dimensions(sent, text, ops, contribs, C)
        if s := interpretation_set(k, sent, text, ops, contribs, dims, C, ti, sat_in, tis[k + 1:]):
            s.update(start=sent.start, end=sent.end)
            sets.append(s)
    head = max(out_sents, key=lambda s: abs(s["ti"]), default=None)
    return {"s0": s0, "sentences": out_sents, "sets": sets,
            "headline": {"sentence": head["k"], "ti": head["ti"], "zone": head["zone"]} if head else None}
