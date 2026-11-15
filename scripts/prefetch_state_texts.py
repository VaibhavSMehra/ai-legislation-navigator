"""Download the texts of the state bills the refetch source will re-split, into the text cache
(data/raw/legiscan/texts/<doc_id>.json), so the pipeline run that follows makes no API calls.

One getBillText query per uncached text; the LegiScan monthly budget still applies (the client
refuses past it). Resumable: cached texts are skipped.

    python scripts/prefetch_state_texts.py [--states NY,NJ] [--limit 25]
"""

from __future__ import annotations

import argparse
import sys
import time

from navigator.pipeline.sources import legiscan as L
from navigator.pipeline.sources.refetch import TEXT_CACHE, RefetchSource, doc_id_of
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore
from navigator.sources.http import HttpClient

ROOT = L.ROOT


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--states", help="comma-separated postal codes (default: every state)")
    ap.add_argument("--limit", type=int, default=25, help="fetch at most N texts (default 25)")
    a = ap.parse_args(argv)
    store = RecordStore()
    with State(ROOT / "data" / "pipeline" / "state.db") as st:
        client = L.LegiScanClient(L.load_api_key(), st, HttpClient(delay=1.0, max_retries=3))
        src = RefetchSource(client, store, states=a.states.split(",") if a.states else None)
        keys = [c["bill_key"] for c in src.changes(None)]
        todo = [(k, doc_id_of(store.load(k))) for k in keys]
        todo = [(k, d) for k, d in todo if not (TEXT_CACHE / f"{d}.json").exists()]
        print(f"{len(keys)} bills to re-split, {len(todo)} texts not cached; fetching up to {a.limit}", flush=True)
        done = failed = 0
        t0 = time.time()
        for k, d in todo[: a.limit]:
            try:
                src.document(d)
                done += 1
            except L.BudgetExceeded as exc:
                print(f"stopped: {exc}", flush=True)
                break
            except Exception as exc:  # noqa: BLE001 - one bad text must not stop the rest
                failed += 1
                print(f"  {k}: {type(exc).__name__}: {exc}", flush=True)
            if (done + failed) % 50 == 0:
                print(f"  {done + failed}/{min(len(todo), a.limit)} ({time.time() - t0:.0f} s; "
                      f"{st.queries('legiscan')} LegiScan queries this month)", flush=True)
        print(f"fetched {done}, failed {failed}; LegiScan queries this month: {st.queries('legiscan')}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
