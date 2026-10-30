"""Tonal scoring on constituency trees (TORF patent: constituency parsing and tonal weight
assignment; cross-sentence saturation propagation).

  operators      modal operators found in a sentence (longest phrase first), each with its iota and
                 governance scope: the phrase containing the operator (its parent node, a VP), so
                 every verb under that VP is governed by it. "No person shall ..." reads with the
                 negated operator ("shall not").
  contributions  verbs whose lemma is in the Verb Constant Dictionary, and context-sensitive
                 qualifiers ("subject to"), each scored beta * iota with the iota of the innermost
                 operator governing it (default_iota when none does).
  TI             the sentence's tonal inference: the sum of its contributions.
  saturation     S_i = TI_i + S_(i-1) * delta, carried through a provision's sentences from S_0.

A Reading (an assignment of choices to the sentence's indeterminacies, see interpret.py) changes
which iota or beta a contribution gets; `tonal_inference(sent, reading)` scores the sentence under
it. The parsed reading is the empty assignment.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from navigator.torf.constants import Constants
from navigator.torf.trees import Node, Sentence

AUXILIARIES = {"be", "have", "do"}


@dataclass
class Operator:
    id: int
    start: int          # word range of the phrase
    end: int
    phrase: str         # as matched ("shall")
    applied: str        # the dictionary entry applied ("shall not" for "No person shall")
    iota: float
    scope: tuple[int, int]
    scope_node: Node = field(repr=False, default=None)


@dataclass
class Contribution:
    id: int
    kind: str           # "verb" | "qualifier"
    start: int
    end: int
    lemma: str
    type: str           # ontological effect type, or the qualifier phrase
    beta: float
    operator: int | None  # governing operator id (None: default iota)
    extended: bool = False


@dataclass
class Reading:
    """Choices that differ from the parsed reading. Empty = the parsed reading."""

    outside: dict[int, set[int]] = field(default_factory=dict)  # operator id -> contribution ids it no longer governs
    beta: dict[int, float] = field(default_factory=dict)        # qualifier contribution id -> beta
    iota: dict[int, float] = field(default_factory=dict)        # operator id -> iota
    times: dict[int, int] = field(default_factory=dict)         # qualifier contribution id -> how many items it limits


def _matches(words: list[str], i: int, phrase: tuple[str, ...]) -> bool:
    return tuple(words[i:i + len(phrase)]) == phrase


def operators(sent: Sentence, C: Constants) -> list[Operator]:
    low = [w.text.lower() for w in sent.words]
    out, i = [], 0
    while i < len(low):
        m = next((m for m in C.modals if _matches(low, i, m.words)), None)
        # A bare "may", "will", "can" is an operator only when tagged as a modal (not "the will").
        if m is None or (sent.words[i].tag != "MD" and low[i] in {"shall", "must", "may", "will", "can", "should"}):
            i += 1
            continue
        pre = sent.preterminal(i)
        node = (pre.parent if pre is not None else None) or sent.tree
        applied = m
        if _negated_subject(node) and (neg := C.negated_subject.get(m.phrase)) and C.modal(neg):
            applied = C.modal(neg)
        out.append(Operator(len(out), i, i + len(m.words), m.phrase, applied.phrase, applied.iota,
                            (node.start, node.end), node))
        i += len(m.words)
    return out


def _negated_subject(scope: Node) -> bool:
    """True when the clause's subject (the NP before the operator's VP) starts with "No"."""
    vp, clause = scope, scope.parent
    while clause is not None and not clause.label.startswith("S"):
        vp, clause = clause, clause.parent
    if clause is None:
        return False
    for c in clause.children:
        if c is vp:
            return False
        if c.label == "NP":
            first = next(n for n in c.walk() if n.is_leaf)
            return first.label.lower() in {"no", "neither"}
    return False


def governing(ops: list[Operator], i: int, sent: Sentence | None = None) -> Operator | None:
    """The innermost operator whose scope contains word i and that comes before it. Governance
    stops at an embedded clause with its own subject (SBAR: "a model that restricts access"
    describes the model; the operator doesn't reach "restricts"), but reaches into an infinitive
    ("shall take steps to protect")."""
    inside = [o for o in ops if o.scope[0] <= i < o.scope[1] and o.end <= i
              and not (sent is not None and _behind_clause(sent, i, o))]
    return min(inside, key=lambda o: o.scope[1] - o.scope[0]) if inside else None


def _behind_clause(sent: Sentence, i: int, op: Operator) -> bool:
    pre = sent.preterminal(i)
    for anc in (pre.ancestors() if pre is not None else ()):
        if anc is op.scope_node:
            return False
        if anc.label == "SBAR":
            return True
    return False


def contributions(sent: Sentence, ops: list[Operator], C: Constants) -> list[Contribution]:
    in_op = {i for o in ops for i in range(o.start, o.end)}
    low = [w.text.lower() for w in sent.words]
    out: list[Contribution] = []
    taken: set[int] = set()
    for phrase, choices in C.context_sensitive.items():
        if not any(c.beta is not None for c in choices):
            continue  # an iota choice ("will") is an operator, handled in interpret.py
        words = tuple(phrase.split())
        for i in range(len(low)):
            if _matches(low, i, words) and not taken & set(range(i, i + len(words))):
                best = max(choices, key=lambda c: c.weight)
                op = governing(ops, i, sent)
                out.append(Contribution(len(out), "qualifier", i, i + len(words), phrase, phrase, float(best.beta),
                                        op.id if op else None))
                taken |= set(range(i, i + len(words)))
    for i, w in enumerate(sent.words):
        if i in in_op or i in taken or not w.tag.startswith("VB") or w.lemma in AUXILIARIES:
            continue
        if _in_definiens(sent, i, C):
            continue  # "... means a service that permits a user to ...": describes, doesn't grant
        if entry := C.verb_beta.get(w.lemma):
            op = governing(ops, i, sent)
            out.append(Contribution(len(out), "verb", i, i + 1, w.lemma, entry[0], entry[1], op.id if op else None,
                                    entry[2]))
    return sorted(out, key=lambda c: c.start)


def _in_definiens(sent: Sentence, i: int, C: Constants) -> bool:
    """True when word i sits in the complement of a clarificative verb ("means", "includes"): the
    words after it say what a term covers; the clarificative verb itself is still scored."""
    # A statutory definition ("The term X means ...") often parses badly at its dashes and "(I)"
    # enumerators, so the tree may not show the definiens under "means": any verb after a
    # definitional "means" in the sentence describes the term.
    if any(w.lemma == "mean" and w.tag in ("VBZ", "VBP") for w in sent.words[:i]):
        return True
    pre = sent.preterminal(i)
    for anc in (pre.ancestors() if pre is not None else ()):
        if anc.label != "VP":
            continue
        head = next((c for c in anc.children if c.is_preterminal and c.label.startswith("VB")), None)
        if head is None or head.start == i:
            continue
        entry = C.verb_beta.get(sent.words[head.start].lemma)
        if entry and entry[0] == "Clarificative" or sent.words[head.start].lemma == "include":
            return True
    return False


def iota_for(c: Contribution, ops: list[Operator], C: Constants, r: Reading) -> tuple[float, int | None]:
    """(iota, operator id) for a contribution under a reading: a narrowed operator hands the word to
    the next operator out, or to the default."""
    by_id = {o.id: o for o in ops}
    op = by_id.get(c.operator) if c.operator is not None else None
    while op is not None and c.id in r.outside.get(op.id, set()):
        outer = [o for o in ops if o is not op and o.scope[0] <= op.start and op.end <= o.scope[1] and o.end <= c.start]
        op = min(outer, key=lambda o: o.scope[1] - o.scope[0]) if outer else None
    if op is None:
        return C.default_iota, None
    return r.iota.get(op.id, op.iota), op.id


def scored(sent: Sentence, ops: list[Operator], contribs: list[Contribution], C: Constants,
           r: Reading | None = None) -> list[dict]:
    r = r or Reading()
    rows = []
    for c in contribs:
        iota, op = iota_for(c, ops, C, r)
        beta = r.beta.get(c.id, c.beta)
        times = r.times.get(c.id, 1)
        rows.append({"id": c.id, "kind": c.kind, "start": c.start, "end": c.end, "lemma": c.lemma, "type": c.type,
                     "beta": beta, "iota": iota, "times": times, "operator": op, "extended": c.extended,
                     "value": round(beta * iota * times, 4)})
    return rows


def tonal_inference(sent: Sentence, ops, contribs, C: Constants, r: Reading | None = None) -> float:
    return round(sum(x["value"] for x in scored(sent, ops, contribs, C, r)), 4)


def saturation(tis: list[float], C: Constants, s0: float = 0.0) -> list[float]:
    out, s = [], s0
    for ti in tis:
        s = ti + s * C.decay
        out.append(round(s, 4))
    return out
