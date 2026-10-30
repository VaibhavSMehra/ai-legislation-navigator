"""Constituency trees as small Python objects, built from Penn-style bracketed strings.

A Sentence pairs the tree with its words (text, lemma, Penn tag, character span in the provision
text). Leaves are numbered left to right, so every node knows the word range it covers; the
governance scope of a node (TORF patent: "the set of nodes that structurally depend on X") is that
range.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_TOKEN = re.compile(r"\(|\)|[^\s()]+")


@dataclass
class Node:
    label: str
    children: list["Node"] = field(default_factory=list)
    start: int = 0  # first word index covered
    end: int = 0    # one past the last word index
    parent: "Node | None" = field(default=None, repr=False)

    @property
    def is_leaf(self) -> bool:
        return not self.children

    @property
    def is_preterminal(self) -> bool:
        return len(self.children) == 1 and self.children[0].is_leaf

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def ancestors(self):
        n = self.parent
        while n is not None:
            yield n
            n = n.parent


def parse_bracketed(s: str) -> Node:
    """'(ROOT (S (NP (DT A) (NN entity)) ...))' -> Node tree with word ranges."""
    tokens = _TOKEN.findall(s)
    pos = 0
    leaf_count = 0

    def node() -> Node:
        nonlocal pos, leaf_count
        assert tokens[pos] == "(", f"expected '(' at token {pos}"
        pos += 1
        n = Node(tokens[pos])
        pos += 1
        n.start = leaf_count
        while tokens[pos] != ")":
            if tokens[pos] == "(":
                c = node()
            else:
                c = Node(tokens[pos], start=leaf_count, end=leaf_count + 1)
                leaf_count += 1
                pos += 1
            c.parent = n
            n.children.append(c)
        pos += 1
        n.end = leaf_count
        return n

    return node()


@dataclass
class Word:
    text: str
    lemma: str
    tag: str
    start: int  # character offsets in the provision text
    end: int


@dataclass
class Sentence:
    tree: Node
    words: list[Word]
    start: int
    end: int

    def preterminal(self, i: int) -> Node | None:
        """The tag node over word i (None if the tree's leaves don't line up with the words, which
        happens when a token itself contains spaces or brackets)."""
        return next((n for n in self.tree.walk() if n.is_preterminal and n.start == i), None)

    def span_text(self, text: str, i: int, j: int) -> str:
        """Provision text of words i..j-1."""
        return text[self.words[i].start:self.words[j - 1].end]


def sentence_from_record(rec: dict) -> Sentence:
    tree = parse_bracketed(rec["tree"])
    words = [Word(*w) for w in rec["words"]]
    return Sentence(tree, words, words[0].start if words else 0, words[-1].end if words else 0)
