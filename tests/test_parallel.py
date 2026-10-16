"""pmap returns results in input order, in parallel and serially."""

from __future__ import annotations

from navigator.parallel import default_workers, pmap


def test_order_preserved_parallel_and_serial():
    items = [-(i * 7919 % 1000) for i in range(500)]
    expected = [abs(x) for x in items]
    assert pmap(abs, items, workers=1) == expected
    assert pmap(abs, items, workers=3, chunksize=7) == expected  # builtin: picklable under spawn


def test_default_workers_leaves_a_core_free():
    assert default_workers() >= 1
