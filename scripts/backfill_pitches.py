"""Write a one-line pitch for every bill with AI sections (navigator/slice/pitch.py), with the local
model. Meant to run overnight in its own PowerShell window; it resumes where it stopped.

Reads the bills from the app's graph (GRAPH_PATH, else data/graph.ttl, else the public graph) and
writes data/processed/pitches.json every 20 bills. A bill whose prompt is unchanged since its last
pitch (or last failed check) is skipped; --retry-dropped tries the failed ones again.

The graph takes ~90 s and several GB to load: stop the app first if memory is short. The model
call uses the chat settings, so a running app and this script share one loaded model.

Usage:
    python scripts/backfill_pitches.py --limit 25     # a test run: the first 25 bills still to do
    python scripts/backfill_pitches.py                # every bill (~3,100 bills, a few hours)
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from app import planner, service  # noqa: E402
from navigator.llm.ollama_client import OllamaClient, OllamaError  # noqa: E402
from navigator.slice import pitch as P  # noqa: E402

SAVE_EVERY = 20


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=0, help="at most N bills this run (0: all)")
    parser.add_argument("--graph", type=Path, default=None, help="graph file (default: the app's)")
    parser.add_argument("--out", type=Path, default=P.PATH)
    parser.add_argument("--retry-dropped", action="store_true", help="retry bills whose pitch failed a check")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    # Placeholder dates ("0000-00-00", a known pipeline follow-up) stay plain text; pitches don't use dates.
    logging.getLogger("rdflib.term").setLevel(logging.ERROR)

    s = planner.settings()
    client = OllamaClient(s["ollama"], s["refuse"])
    info = client.check()
    import yaml
    chat = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8")).get("chat") or {}
    version, max_tokens = chat.get("pitch_version", "pt1"), (chat.get("max_output_tokens") or {}).get("pitch", 120)
    print(f"Ollama {info['server_version']}: {info['model']} ({info['quantization']}), pitch prompt {version}")

    path = args.graph or service.graph_path()
    t0 = time.time()
    print(f"Loading {path.name} ...", flush=True)
    g = service._parse(path)
    bills = P.bills(g)
    del g
    print(f"{len(bills)} bills with AI sections ({time.time() - t0:.0f} s)", flush=True)

    import json
    records = json.loads(args.out.read_text(encoding="utf-8"))["bills"] if args.out.exists() else {}
    todo = []
    for b in bills:
        user = P.prompt(b)
        old = records.get(b["id"]) or {}
        fresh = old.get("input") == P.input_hash(user) and old.get("version") == version and old.get("model") == client.model
        if not fresh or (args.retry_dropped and not old.get("pitch")):
            todo.append((b, user))
    print(f"{len(todo)} to write ({len(bills) - len(todo)} up to date)"
          + (f"; this run does the first {args.limit}" if args.limit and args.limit < len(todo) else ""), flush=True)
    if args.limit:
        todo = todo[:args.limit]

    run = {"model": client.model, "version": version, "started": _now()}
    kept = dropped = failed = 0
    t1 = time.time()
    try:
        for k, (b, user) in enumerate(todo, 1):
            try:
                r = client.chat_json(P.SYSTEM, user, P.SCHEMA, max_tokens, retries=2)
            except OllamaError as exc:
                failed += 1
                print(f"  {b['id']}: {exc}", flush=True)
                continue  # not recorded: the next run tries it again
            res = P.review(b, r.data, user)
            out = res if "pitch" in res else None
            records[b["id"]] = {"pitch": out["pitch"] if out else "", "provisions": out["provisions"] if out else [],
                                "model": client.model, "version": version, "input": P.input_hash(user), "at": _now()}
            if not out:  # why it was dropped, and the model's draft, for review
                records[b["id"]].update(dropped=res["reason"], draft=res["draft"])
                print(f"  dropped {b['bill']}: {res['reason']}", flush=True)
            kept, dropped = kept + bool(out), dropped + (not out)
            if k % SAVE_EVERY == 0 or k == len(todo):
                P.save(args.out, records, {**run, "updated": _now()})
                rate = (time.time() - t1) / k
                print(f"  {k}/{len(todo)}  kept {kept}, dropped {dropped}, failed {failed}  "
                      f"{rate:.1f} s/bill, ~{rate * (len(todo) - k) / 60:.0f} min left", flush=True)
    except KeyboardInterrupt:
        print("Stopped; saving what is done.")
    P.save(args.out, records, {**run, "updated": _now()})
    have = sum(1 for v in records.values() if v.get("pitch"))
    print(f"Done: kept {kept}, dropped {dropped}, failed {failed}; {have} of {len(bills)} bills have a pitch "
          f"-> {args.out}")
    return 0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


if __name__ == "__main__":
    sys.exit(main())
