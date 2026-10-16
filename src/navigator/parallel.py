"""Ordered CPU parallelism for per-file and per-bill work.

`pmap` runs a function over items in worker processes and returns results in input
order, so output files are identical to a serial run. `workers=1` runs in-process,
which is easier to debug and is what tests use for the serial baseline.

Windows starts workers with "spawn": worker functions must be defined at module top
level, and scripts must keep their `if __name__ == "__main__":` guard. Expensive setup
(compiled regexes, config) goes in an `initializer` that runs once per worker.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from typing import Any


def default_workers() -> int:
    """All logical cores minus one, so the machine stays responsive."""
    return max(1, (os.cpu_count() or 2) - 1)


def pmap(
    func: Callable[[Any], Any],
    items: Sequence[Any] | Iterable[Any],
    workers: int | None = None,
    initializer: Callable[..., None] | None = None,
    initargs: tuple = (),
    chunksize: int | None = None,
) -> list[Any]:
    """Map `func` over `items` in parallel; results come back in input order."""
    items = list(items)
    workers = default_workers() if workers is None else max(1, workers)
    if workers == 1 or len(items) < 2:
        if initializer:
            initializer(*initargs)
        return [func(x) for x in items]
    # Several chunks per worker balances uneven item sizes (a 9 MB NDAA next to 2 KB resolutions).
    chunksize = chunksize or max(1, len(items) // (workers * 8))
    with ProcessPoolExecutor(max_workers=workers, initializer=initializer, initargs=initargs) as ex:
        return list(ex.map(func, items, chunksize=chunksize))
