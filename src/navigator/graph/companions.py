"""Near-identical text detection between bills (House/Senate companions).

Text is reduced to word 5-shingles (lowercased, punctuation dropped) and hashed with
blake2b, which is stable across processes (Python's built-in hash is not). Comparing every
House bill with every Senate bill exactly would be slow, so pairs are first proposed by
shared rare shingles (an inverted index), then scored with exact Jaccard and containment.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from hashlib import blake2b
from itertools import combinations

_WORD = re.compile(r"[a-z0-9]+")


def shingles(text: str, k: int = 5) -> frozenset[int]:
    words = _WORD.findall(text.lower())
    return frozenset(
        int.from_bytes(blake2b(" ".join(words[i:i + k]).encode(), digest_size=8).digest(), "big")
        for i in range(max(0, len(words) - k + 1))
    )


def similarity(a: frozenset[int], b: frozenset[int]) -> tuple[float, float]:
    """(Jaccard, containment = overlap / smaller set)."""
    if not a or not b:
        return 0.0, 0.0
    inter = len(a & b)
    return inter / len(a | b), inter / min(len(a), len(b))


def candidate_pairs(sets: dict[str, frozenset[int]], allowed, rare_max_bills: int = 10,
                    min_shared: int = 20) -> list[tuple[str, str]]:
    """Pairs sharing at least `min_shared` shingles that appear in at most `rare_max_bills` bills."""
    index: dict[int, list[str]] = defaultdict(list)
    for key in sorted(sets):
        for h in sets[key]:
            index[h].append(key)
    shared: Counter = Counter()
    for keys in index.values():
        if 2 <= len(keys) <= rare_max_bills:
            for a, b in combinations(keys, 2):
                if allowed(a, b):
                    shared[(a, b)] += 1
    return sorted(p for p, n in shared.items() if n >= min_shared)
