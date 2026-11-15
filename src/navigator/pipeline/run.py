"""`python -m navigator.pipeline run`: one unattended pipeline run (the nightly job).

  1. lock          data/pipeline/run.lock holds the run's process ID; a second run exits at once.
                   A lock whose process is gone (a crashed run) is taken over immediately; age
                   (LOCK_STALE_HOURS) decides only when the process can't be identified
  2. collect       each source: what changed since its cursor; fetch only those bills, in memory
                   (navigator.pipeline.ingest)
  3. screen        unit rules -> AI sections -> queue; labels from the model cache when possible
                   (navigator.pipeline.process)
  4. classify      drain the queue with the local model until --max-llm-minutes (worker.py)
  5. graph         upsert every bill touched this run (validated; one named graph per bill); a bill
                   that no longer has AI sections is removed; then mark the bills seen
  6. export        data/graph.ttl, data/graph.public.ttl.gz, data/graph.version (the app reloads
                   with GRAPH_RELOAD=on), then rebuild the semantic index for the new sections
  7. summary       data/pipeline/logs/run-<id>.json and the runs table in state.db

--dry-run lists, fetches and screens, and reports what would be queued; it writes nothing (no
state, records, queue, graph or cursor changes). Sources: federal (GovInfo + Congress.gov),
legiscan (every state in config/pipeline.yaml; the first run loads them from bulk datasets) and
openstates (the Open States bulk files downloaded into data/raw/openstates/).

`python -m navigator.pipeline update-states`: the nightly Open States check: status changes for the
current sessions, within the request budget (navigator.pipeline.sources.openstates.update_states).

`python -m navigator.pipeline backfill --states AR,MT,NV,CO,OR`: a run of the openstates source
alone over the given states, at most --limit bills (default 25), with TORF scoring capped at
--max-torf-minutes (default 10); re-run it until nothing is left (bills already done skip on their
change tokens, so it is idempotent and resumable).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

from navigator.pipeline import ingest, worker
from navigator.pipeline.process import Processor
from navigator.pipeline.state import State, utc_now
from navigator.pipeline.store import RecordStore

log = logging.getLogger("navigator.pipeline")
ROOT = Path(__file__).resolve().parents[3]
PIPE = ROOT / "data" / "pipeline"
LOCK = PIPE / "run.lock"
LOGS = PIPE / "logs"
LOCK_STALE_HOURS = 12
SOURCES = ("federal", "legiscan", "openstates", "refetch")
BACKFILL_LIMIT = 25
# A backfill's TORF scoring cap: without one, a run spends its leftover time on the whole backlog of
# sections no run has scored (hours for an all-state load) before anything reaches the graph.
BACKFILL_TORF_MINUTES = 10


class Locked(RuntimeError):
    pass


class UnknownSource(ValueError):
    pass


def process_alive(pid: int) -> bool | None:
    """True if a Python process with this ID is running, False if not, None if it can't be told.

    Windows: OpenProcess + GetExitCodeProcess (os.kill(pid, 0) would terminate the process there),
    and the executable name must contain "python", so a reused ID of another program doesn't count.
    Elsewhere: os.kill(pid, 0), which only checks."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False if ctypes.get_last_error() == 87 else None  # 87: no such process
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            if code.value != 259:  # STILL_ACTIVE
                return False
            buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return "python" in buf.value.lower()
            return True
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


class RunLock:
    """An exclusive lock file, holding the run's process ID. Exists for the whole run; removed at the
    end, even on errors.

    A lock already there belongs to another run unless its process has gone: a dead (or non-Python)
    process ID means that run crashed, and the lock is taken over at once. A live one is never taken
    over, however old (a hung run is still a run). Only when the process can't be identified does age
    decide: older than stale_hours is taken over."""

    def __init__(self, path: Path = LOCK, stale_hours: float = LOCK_STALE_HOURS) -> None:
        self.path, self.stale_hours = path, stale_hours
        self.took_over = False

    def _holder(self) -> tuple[int | None, float]:
        try:
            pid = int(json.loads(self.path.read_text(encoding="utf-8")).get("pid"))
        except (OSError, ValueError, TypeError, AttributeError):
            pid = None
        try:
            age_h = (time.time() - self.path.stat().st_mtime) / 3600
        except OSError:
            age_h = 0.0
        return pid, age_h

    def __enter__(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                pid, age_h = self._holder()
                alive = process_alive(pid) if pid is not None else None
                if alive or (alive is None and age_h < self.stale_hours):
                    who = f"process {pid}" if pid is not None else "an unidentified process"
                    raise Locked(f"another run ({who}) holds {self.path.name}, started {age_h:.1f} h ago") from None
                why = f"process {pid} is not running" if alive is False else f"{age_h:.1f} h old"
                log.warning("taking over the lock (%s): the previous run crashed", why)
                self.path.unlink(missing_ok=True)
                self.took_over = True
                continue
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps({"pid": os.getpid(), "started": utc_now()}))
            return self
        raise Locked("could not take the lock")

    def __exit__(self, *exc) -> None:
        self.path.unlink(missing_ok=True)


class CountingSession(requests.Session):
    """Counts HTTP requests, for the run summary's API query counts."""

    def __init__(self) -> None:
        super().__init__()
        self.count = 0

    def request(self, *a, **k):
        self.count += 1
        return super().request(*a, **k)


def make_source(name: str, session: requests.Session, state: State | None = None, states: list[str] | None = None):
    from navigator.sources import congress, govinfo
    from navigator.sources.http import HttpClient
    cfg_all = yaml.safe_load((ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8"))
    http = HttpClient(delay=1.0, max_retries=3, session=session)
    if name == "openstates":
        from navigator.pipeline.sources import openstates as O
        states = states or [s.upper() for s in cfg_all.get("openstates", {}).get("states", [])]
        return O.OpenStatesBulk(O.OpenStatesClient(O.load_api_key(), state, http), states)
    if name == "refetch":  # re-split LegiScan state bills saved as one block (sources/refetch.py)
        from navigator.pipeline.sources import legiscan as L
        from navigator.pipeline.sources.refetch import RefetchSource
        return RefetchSource(L.LegiScanClient(L.load_api_key(), state, http), states=states)
    if name == "legiscan":
        from navigator.pipeline.sources import legiscan as L
        states = cfg_all["legiscan"].get("states", "ALL")
        states = L.ALL_STATES if states == "ALL" else [s.upper() for s in states]
        return L.LegiScanStates(L.LegiScanClient(L.load_api_key(), state, http), states)
    if name != "federal":
        raise UnknownSource(f"unknown source {name!r} (sources: {', '.join(SOURCES)})")
    from navigator.pipeline.sources.federal import FederalSource
    cfg = cfg_all["federal"]
    return FederalSource(govinfo.GovInfoClient(govinfo.load_api_key(), http),
                         congress.CongressClient(congress.load_api_key(), http),
                         congress_number=int(cfg["congress"]), bill_types=tuple(cfg["bill_types"]))


class DryStore(RecordStore):
    """Reads the real records (to compare versions) and keeps writes in memory."""

    def __init__(self, real: RecordStore) -> None:
        super().__init__(real.root)
        self.saved: dict[str, dict] = {}

    def load(self, bill_id):
        return self.saved.get(bill_id) or super().load(bill_id)

    def save(self, rec):
        self.saved[rec["id"]] = rec


def rebuild_semantic_index() -> str:
    """Re-embed the sections of the newly exported graph (local model), so semantic search covers
    new bills after the app reloads. Returns "ok" or why it didn't."""
    script = ROOT / "scripts" / "build_semantic_index.py"
    if not script.exists():
        return "skipped: no build script"
    try:
        r = subprocess.run([sys.executable, str(script)], cwd=ROOT, capture_output=True, text=True, timeout=3600)
    except subprocess.TimeoutExpired:  # a slow rebuild must not stop the run; rerun the script later
        return "timed out after 60 min (run scripts/build_semantic_index.py later)"
    return "ok" if r.returncode == 0 else f"failed (exit {r.returncode}): {r.stderr.strip()[-300:]}"


def run(sources=("federal",), since: str | None = None, limit: int | None = None, max_llm_minutes: float | None = None,
        dry_run: bool = False, state_path: Path = PIPE / "state.db", store: RecordStore | None = None,
        graph=None, make=make_source, classifier=None, cached_classifier=None, tasks=None, cached_tasks=None,
        matcher=None, semantic: bool = True, logs: Path = LOGS, torf_updater=None,
        concurrency: int | None = None, until_done: bool = False, checkpoint_minutes: float = 120,
        max_torf_minutes: float | None = None, states: list[str] | None = None) -> dict:
    """One run. The keyword arguments after dry_run let tests inject fakes; by default everything
    is real: Ollama classifier, record store, pyoxigraph graph.

    until_done: keep going in rounds of checkpoint_minutes (classify, enrich, write the graph, export)
    until nothing is left to classify and every section has TORF scores; otherwise one round within
    max_llm_minutes. max_torf_minutes caps TORF scoring for the whole run (None: no cap). states:
    the states an openstates source reads (default: config/pipeline.yaml openstates.states)."""
    for s in sources:
        if s not in SOURCES:
            raise UnknownSource(f"unknown source {s!r} (sources: {', '.join(SOURCES)})")
    lcfg = yaml.safe_load((ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8")).get("legiscan", {})
    if concurrency is None:  # parallel model requests: config/llm.yaml (match OLLAMA_NUM_PARALLEL)
        concurrency = int(yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))["ollama"]["concurrency"])
    started, t0 = utc_now(), time.perf_counter()
    store = store or RecordStore()
    tmp_dir = None
    real_state_path = Path(state_path)
    if dry_run:  # work on a copy of the state, so nothing real changes (API query counts excepted)
        tmp_dir = Path(tempfile.mkdtemp(prefix="pipeline-dry-"))
        if Path(state_path).exists():
            shutil.copy(state_path, tmp_dir / "state.db")
        state_path, store = tmp_dir / "state.db", DryStore(store)
    summary = {"started": started, "dry_run": dry_run, "sources": {}, "sections_queued": 0, "from_cache": 0,
               "model_calls": 0, "bills_updated": 0, "bills_removed": 0, "graph_failures": [], "failures": [],
               "api_queries": {}, "exported": None, "semantic_index": None}
    st = State(state_path)
    run_id = None if dry_run else st.start_run(started)
    try:
        if matcher is None:
            from navigator.slice.matcher import Matcher
            matcher = Matcher.from_markdown(ROOT / "data" / "vocabulary.md")
        if cached_classifier is None and not dry_run:
            cached_classifier = worker.make_classifier(cache_only=True)
        if cached_tasks is None and not dry_run:
            from navigator.slice.llm_tasks import Tasks
            cached_tasks = Tasks()
            cached_tasks.cache_only = True
        proc = Processor(st, store, classifier=cached_classifier, tasks=cached_tasks, matcher=matcher,
                         exclude_state_sections=tuple(lcfg.get("exclude_sections", ["Preamble"])))
        touched: dict[str, dict] = {}  # bill id -> processed record
        seen: list[tuple[str, ingest.Fetched]] = []
        collections: dict[str, ingest.Collection] = {}
        for name in sources:
            session = CountingSession()
            src = make(name, session) if make is not make_source else make_source(name, session, st, states)
            c = ingest.collect(src, st, since=since, limit=limit, store=store)
            s = c.summary()
            queued = from_cache = ai_bills = 0
            for f in c.changed:
                processed, res = proc.process(f.record)
                # Noted on the saved record so a run that stops before the graph has it can resume it unfetched.
                processed.setdefault("pipeline", {}).update(change_token=f.change_token, fetch_hash=f.record_hash)
                store.save(processed)
                queued, from_cache = queued + res.queued, from_cache + res.from_cache
                ai_bills += res.ai_sections > 0
                touched[processed["id"]] = processed
                seen.append((name, f))
            for f in c.resumed:  # processed by a run that stopped early: its sections are already queued
                touched[f.record["id"]] = f.record
                seen.append((name, f))
            s.update(sections_queued=queued, from_cache=from_cache, bills_with_ai_sections=ai_bills)
            summary["sources"][name] = s
            summary["sections_queued"] += queued
            summary["from_cache"] += from_cache
            summary["failures"] += [{"source": name, **x} for x in c.failures]
            summary["api_queries"][name] = session.count
            if getattr(src, "stats", None):  # per state: file, bills, no text, screened out, matched to LegiScan
                s["states"] = src.stats
            collections[name] = c  # finished below, once the graph has the bills

        if dry_run:
            summary["would_queue"] = summary["sections_queued"]
            return _finish(summary, st, run_id, t0, logs, dry_run)

        clf = classifier or worker.make_classifier()
        if tasks is None:
            from navigator.slice.llm_tasks import Tasks
            tasks = Tasks()
        from navigator.pipeline import enrich
        torf = torf_updater if torf_updater is not None else enrich.TorfUpdater()
        if graph is None:
            from navigator.pipeline.graph import GraphStore
            graph = GraphStore()
        summary.update(summaries=0, torf_sections=0, rounds=0,
                       worker={"done": 0, "failed": 0, "stale": 0, "minutes": 0.0, "pending_left": None})
        torf_time = TorfTime(max_torf_minutes)
        pending = dict(touched)  # bills to (re)write in the graph at the end of this round
        if "refetch" in sources:  # a re-split bill whose run stopped before the graph had it: write it this time
            from navigator.pipeline.sources.refetch import PREFIX
            in_graph = set(graph.bill_ids())
            for rec in store.all():
                if (rec.get("sections") and rec["id"] not in in_graph and rec["id"] not in pending
                        and str((rec.get("pipeline") or {}).get("change_token") or "").startswith(PREFIX)):
                    pending[rec["id"]] = rec
        while True:
            # 1. Classify: one round's budget (--until-done: a checkpoint's worth; otherwise --max-llm-minutes).
            budget = checkpoint_minutes if until_done else max_llm_minutes
            w = worker.drain(st, store, clf, tasks=tasks, matcher=matcher, max_minutes=budget,
                             priority=list(lcfg.get("priority", [])), concurrency=concurrency,
                             spread=bool(lcfg.get("queue_spread", False)))
            for k in ("done", "failed", "stale"):
                summary["worker"][k] += w[k]
            summary["worker"]["minutes"] = round(summary["worker"]["minutes"] + w["minutes"], 2)
            summary["worker"]["pending_left"] = w["pending_left"]
            summary["model_calls"] += w["model_calls"]
            summary["failures"] += [{"stage": "classify", **x} for x in w["failures"]]
            for bill_key in w["bills"]:  # labeled this round (including sections left from earlier runs)
                if rec := store.load(bill_key):
                    pending[bill_key] = rec

            # 2. Enrich: summaries (within the model-time budget) and TORF (within its own limit).
            t_enrich = time.perf_counter()
            for bid in list(pending):
                rec = store.load(bid) or pending[bid]
                if not rec["sections"]:
                    continue
                if until_done or budget is None or w["minutes"] + (time.perf_counter() - t_enrich) / 60 < budget:
                    try:
                        if enrich.summarize(tasks, rec):
                            summary["summaries"] += 1
                    except Exception as exc:  # noqa: BLE001 - a summary failure must not block the bill
                        summary["failures"].append({"stage": "summary", "bill": bid, "error": f"{type(exc).__name__}: {exc}"})
                try:
                    summary["torf_sections"] += torf.update(rec, deadline=torf_time.start())
                except Exception as exc:  # noqa: BLE001
                    summary["failures"].append({"stage": "torf", "bill": bid, "error": f"{type(exc).__name__}: {exc}"})
                finally:
                    torf_time.stop()
                store.save(rec)
                pending[bid] = rec
            # TORF time left over goes to sections scored in no earlier run (any bill, not only this round's).
            torf_backlog = 0
            if getattr(torf, "enabled", False):
                try:
                    summary["torf_sections"] += torf.backlog(store, deadline=torf_time.start())
                finally:
                    torf_time.stop()
                torf_backlog = torf.remaining(store)
            torf.save()

            # 3. The graph: one validated upsert per pending bill; a bill with no AI sections leaves it.
            in_graph = set(graph.bill_ids())
            ok_bills, round_updates = set(), 0
            for bid, rec in pending.items():
                rec = store.load(bid) or rec
                if not rec["sections"]:
                    if bid in in_graph:
                        graph.remove_bill(bid)
                        summary["bills_removed"] += 1
                        round_updates += 1
                    ok_bills.add(bid)
                    continue
                r = graph.upsert_bill(rec)
                if r.ok:
                    summary["bills_updated"] += 1
                    round_updates += 1
                    ok_bills.add(bid)
                else:
                    summary["graph_failures"].append({"bill": bid, "reason": r.reason})
                    rec.setdefault("pipeline", {})["change_token"] = None  # fetched again next run, not resumed
                    store.save(rec)
            pending = {}
            if summary["rounds"] == 0:
                for name, f in seen:  # seen only once the graph has them, so a failed bill is fetched again next run
                    if f.record["id"] in ok_bills:
                        ingest.mark_seen(st, name, f)
                for name, c in collections.items():
                    # The cursor moves only when every change was handled, the graph included.
                    summary["sources"][name]["cursor_advanced"] = not summary["graph_failures"] and ingest.finish(st, c)
            summary["rounds"] += 1

            # 4. Export (the app reloads with GRAPH_RELOAD=on); TORF alone just bumps the version.
            if round_updates:
                summary["exported"] = graph.export()
                if semantic:
                    summary["semantic_index"] = rebuild_semantic_index()
            elif getattr(torf, "updated", 0):
                graph.bump_version()
            log.info("round %d: %d sections classified, %d left; %d bills written; TORF backlog %d",
                     summary["rounds"], w["done"], w["pending_left"], round_updates, torf_backlog)
            if not until_done or (w["pending_left"] == 0 and torf_backlog == 0):
                break
            if not w["done"] and not w["stopped_for_time"] and torf_backlog and torf_time.spent:
                break  # nothing left to classify and the TORF time is spent
        summary["torf_backlog"] = torf.remaining(store) if getattr(torf, "enabled", False) else 0
        return _finish(summary, st, run_id, t0, logs, dry_run)
    finally:
        used = st.db.execute("SELECT source, month, queries FROM api_usage").fetchall() if dry_run else []
        st.close()
        if tmp_dir and used:  # only when the dry run made counted queries
            with State(real_state_path) as real:
                for source, month, n in used:
                    extra = n - real.queries(source, month)
                    if extra > 0:
                        real.count_queries(source, extra, month)
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _finish(summary: dict, st: State, run_id: int | None, t0: float, logs: Path, dry_run: bool) -> dict:
    summary["finished"] = utc_now()
    summary["seconds"] = round(time.perf_counter() - t0, 1)
    summary["changes_seen"] = sum(s["changes_seen"] for s in summary["sources"].values())
    summary["fetched"] = sum(s["fetched"] for s in summary["sources"].values())
    summary["skipped"] = sum(s["skipped"] for s in summary["sources"].values())
    summary["changed"] = sum(s["changed"] for s in summary["sources"].values())
    summary["resumed"] = sum(s.get("resumed", 0) for s in summary["sources"].values())
    if not dry_run:
        summary["run_id"] = run_id
        st.finish_run(run_id, summary)
        logs.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        (logs / f"run-{run_id}-{stamp}.json").write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
    return summary


class TorfTime:
    """--max-torf-minutes as TORF time actually spent, summed over the run's rounds. (A deadline set
    when the run starts is used up by classification before TORF ever runs.) Each TORF step asks
    start() for its deadline and calls stop() after; None means no limit."""

    def __init__(self, minutes: float | None, clock=time.monotonic) -> None:
        self.left = minutes * 60 if minutes is not None else None
        self.clock, self._t = clock, None

    def start(self) -> float | None:
        self._t = self.clock()
        return None if self.left is None else self._t + max(0.0, self.left)

    def stop(self) -> None:
        if self.left is not None and self._t is not None:
            self.left -= self.clock() - self._t
        self._t = None

    @property
    def spent(self) -> bool:
        return self.left is not None and self.left <= 0


class KeepAwake:
    """Windows: keep the computer from sleeping while a long --until-done run works (released at the
    end, even on errors). Elsewhere a no-op."""

    def __enter__(self):
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        return self

    def __exit__(self, *exc):
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # ES_CONTINUOUS: back to normal


def update_states_main(args) -> int:
    """The update-states command: one locked pass, its summary saved beside the run logs."""
    from navigator.pipeline.graph import GraphStore
    from navigator.pipeline.sources import legiscan as L
    from navigator.pipeline.sources import openstates as O
    from navigator.sources.http import HttpClient
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("rdflib.term").setLevel(logging.ERROR)  # placeholder dates in the graph (a known follow-up)
    cfg = O.config()
    budget = args.max_requests if args.max_requests is not None else int(cfg["nightly_budget"])
    states = [x.strip().upper() for x in args.states.split(",")] if args.states else L.ALL_STATES
    try:
        with RunLock(), State(PIPE / "state.db") as st:
            client = O.OpenStatesClient(O.load_api_key(), st, HttpClient(delay=float(cfg["pause_seconds"]), max_retries=2), budget)
            s = O.update_states(client, RecordStore(), None if args.dry_run else GraphStore(), states, dry_run=args.dry_run)
            waiting = st.needs_text()
    except Locked as exc:
        print(f"Not started: {exc}")
        return 2
    LOGS.mkdir(parents=True, exist_ok=True)
    stamp = utc_now().replace(":", "").replace("-", "")
    (LOGS / f"update-states-{stamp}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
    done = sum(1 for x in s["states"].values() if x.get("done"))
    print(f"{'DRY RUN: ' if args.dry_run else ''}{s['requests']} of {budget} requests; {done} of {len(states)} states done"
          f"{' (the API daily limit stopped it)' if s['rate_limited'] else ' (budget reached)' if s['budget_reached'] else ''}"
          f"; {s['status_updated']} status updates, {s['needs_text']} "
          f"need text, {s['unchanged']} unchanged, {s['untracked']} not tracked; {len(s['graph_failures'])} graph failures; "
          f"waiting for text: {waiting}")
    if s["exported"]:
        print(f"exported graph version {s['exported']['version']} ({s['exported']['bills']} bills)")
    return 1 if s["graph_failures"] else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m navigator.pipeline", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="one pipeline run")
    r.add_argument("--sources", default="federal", help="comma-separated: federal, legiscan (default federal; the nightly job adds legiscan once states are switched on)")
    r.add_argument("--since", help="UTC ISO timestamp; default: each source's cursor (first run: the last day)")
    r.add_argument("--limit", type=int, help="fetch at most N changed bills per source")
    r.add_argument("--max-llm-minutes", type=float, help="stop classifying after M minutes; the rest waits")
    r.add_argument("--dry-run", action="store_true", help="list, fetch and screen; write nothing")
    r.add_argument("--no-semantic", action="store_true", help="don't rebuild the semantic index after export")
    r.add_argument("--until-done", action="store_true",
                   help="keep classifying (no time cap) until the queue and the TORF backlog are empty, exporting at checkpoints")
    r.add_argument("--checkpoint-minutes", type=float, default=120, help="with --until-done: export this often (default 120)")
    r.add_argument("--max-torf-minutes", type=float, help="cap TORF scoring per run; the rest is scored by later runs")
    r.add_argument("--states", help="refetch only: comma-separated postal codes (default: every state)")
    b = sub.add_parser("backfill", help="load state bills from the Open States bulk files (data/raw/openstates/)")
    b.add_argument("--states", required=True, help="comma-separated postal codes, e.g. AR,MT,NV,CO,OR")
    b.add_argument("--limit", type=int, default=BACKFILL_LIMIT, help=f"fetch at most N bills (default {BACKFILL_LIMIT})")
    b.add_argument("--max-llm-minutes", type=float, help="stop classifying after M minutes; the rest waits")
    b.add_argument("--dry-run", action="store_true", help="read, screen and match; write nothing")
    b.add_argument("--no-semantic", action="store_true", help="don't rebuild the semantic index after export")
    b.add_argument("--max-torf-minutes", type=float, default=BACKFILL_TORF_MINUTES,
                   help=f"cap TORF scoring (default {BACKFILL_TORF_MINUTES}); the backlog is scored by later runs")
    u = sub.add_parser("update-states", help="nightly: status changes from the Open States API (current sessions)")
    u.add_argument("--states", help="comma-separated postal codes (default: every state)")
    u.add_argument("--max-requests", type=int, help="request budget (default: config/pipeline.yaml openstates.nightly_budget)")
    u.add_argument("--dry-run", action="store_true", help="read the API and report; write nothing (requests still count)")
    args = ap.parse_args(argv)
    if args.command == "update-states":
        return update_states_main(args)
    if args.command == "backfill":
        args.sources, args.since, args.until_done, args.checkpoint_minutes = "openstates", None, False, 120
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        with RunLock(), (KeepAwake() if args.until_done else contextlib.nullcontext()):
            s = run(sources=tuple(x.strip() for x in args.sources.split(",") if x.strip()), since=args.since,
                    limit=args.limit, max_llm_minutes=args.max_llm_minutes, dry_run=args.dry_run,
                    semantic=not args.no_semantic, until_done=args.until_done,
                    checkpoint_minutes=args.checkpoint_minutes, max_torf_minutes=args.max_torf_minutes,
                    states=[x.strip().upper() for x in args.states.split(",")] if getattr(args, "states", None) else None)
        if "refetch" in args.sources and not args.dry_run:
            from navigator.pipeline.sources.refetch import restore_tokens
            with State(PIPE / "state.db") as st:
                print(f"restored the LegiScan change_hash of {restore_tokens(st)} re-split bills")
    except Locked as exc:
        print(f"Not started: {exc}")
        return 2
    except UnknownSource as exc:
        print(f"Not started: {exc}")
        return 2
    print(f"{'DRY RUN: ' if s['dry_run'] else ''}{s['changes_seen']} changes seen, {s['skipped']} skipped (already seen), "
          f"{s['fetched']} fetched, {s['changed']} changed; {s['sections_queued']} sections queued, "
          f"{s['from_cache']} labeled from cache; {s['model_calls']} model calls; {s['bills_updated']} bills updated, "
          f"{s['bills_removed']} removed; {len(s['failures']) + len(s['graph_failures'])} failures; "
          f"API queries {s['api_queries']}; {s['seconds']} s")
    for st_code, x in (s["sources"].get("openstates", {}).get("states") or {}).items():
        print(f"  {st_code}: " + (f"{x['bills']} bills in {x['file']} (session {x['session']}); {x['drafts']} draft requests, {x['no_text']} without "
                                  f"text, {x['screened_out']} without AI terms, {x['candidates']} candidates, "
                                  f"{x['matched_legiscan']} matched to LegiScan bills, {x.get('replaced_legiscan', 0)} replacing LegiScan "
                                  f"records that had no sections" if x.get("file")
                                  else "no bulk file in data/raw/openstates/"))
    if s.get("exported"):
        print(f"exported graph version {s['exported']['version']} ({s['exported']['bills']} bills); "
              f"semantic index: {s['semantic_index']}")
    return 1 if (s["failures"] or s["graph_failures"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
