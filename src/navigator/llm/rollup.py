"""Roll section-level taxonomy labels up to one final classification per bill.

Primary code: most supporting sections, then high-confidence labels, then sections where its
cluster was stage 1's main cluster, then code order. Codes that came only from the
cross-cutting check can be primary only if the bill has no other codes.
"""

from __future__ import annotations

from collections import Counter, defaultdict


def rollup(labels: list[dict], main_cluster: dict[str, str]) -> dict[str, dict]:
    """bill -> primary code, runner-up, tie flag, secondary codes, and per-code evidence counts."""
    support: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    high: dict[str, Counter] = defaultdict(Counter)
    main: dict[str, Counter] = defaultdict(Counter)
    sector: dict[str, set] = defaultdict(set)  # codes with at least one label not from the cross-cutting check
    for lab in labels:
        if lab["status"] != "accepted":
            continue
        b, c = lab["bill"], lab["code"]
        support[b][c].add(lab["unit_id"])
        high[b][c] += lab.get("confidence") == "high"
        main[b][c] += main_cluster.get(lab["unit_id"]) == lab["cluster"]
        if lab.get("via") != "cross_cutting":
            sector[b].add(c)
    out = {}
    for b, codes in support.items():
        key = lambda c: (-len(codes[c]), -high[b][c], -main[b][c], c)  # noqa: E731
        ranked = sorted(codes, key=key)
        eligible = [c for c in ranked if c in sector[b]] or ranked  # fix 1: cross-cutting only as a fallback
        primary = eligible[0]
        runner = eligible[1] if len(eligible) > 1 else ""
        out[b] = {
            "primary": primary, "runner_up": runner,
            "tie": bool(runner) and key(primary)[:3] == key(runner)[:3],
            "fallback_cross_cutting": primary not in sector[b],
            "secondary": [c for c in ranked if c != primary],
            "support": {c: len(codes[c]) for c in ranked}, "high": dict(high[b]),
        }
    return out
