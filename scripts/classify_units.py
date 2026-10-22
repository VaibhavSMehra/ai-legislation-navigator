"""Classify units against the client taxonomy with a local model (Ollama). PRELIMINARY.

Two stages per unit (src/navigator/llm/classify.py). Every call is cached on disk, keyed by
section text hash, stage, cluster, prompt version, taxonomy version, provider, and model.
A label is accepted when its code belongs to the cluster called, its evidence quote is a
verbatim substring of the section, and the JSON is valid; everything else goes to review.

Outputs in data/processed/taxonomy/ (or --out):
  stage1.jsonl        qualifies / clusters / reason per unit
  labels.jsonl        every stage-2 label with status (accepted / review) and problems
  accepted_labels.jsonl  accepted labels, read by scripts/build_graph.py as hasTopic edges
  run_stats.json      calls, seconds per call, tokens, peak GPU memory, context warnings

Usage:
    python scripts/classify_units.py                          # the 45-bill sample units
    python scripts/classify_units.py --limit 20 --concurrency 2 --no-cache-read --out <dir>
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from fetch_candidates import utc_now  # noqa: E402
from navigator.llm import classify as C  # noqa: E402
from navigator.llm.cache import DiskCache  # noqa: E402
from navigator.llm.ollama_client import OllamaClient  # noqa: E402
from navigator.tagging.legal_effect import Lexicon  # noqa: E402

UNITS = ROOT / "data" / "processed" / "units"


class GpuMonitor:
    """Samples nvidia-smi memory.used once a second; reports the peak (MiB)."""

    def __init__(self) -> None:
        self.peak, self._stop = 0, threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=5).stdout
                self.peak = max(self.peak, int(out.split()[0]))
            except Exception:
                pass
            self._stop.wait(1.0)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=5)


def load_definitions() -> dict[tuple[str, str], str]:
    """(bill, term lower) -> definition excerpt, from the graph's DefinedTerm nodes."""
    out = {}
    path = ROOT / "data" / "processed" / "graph" / "nodes.csv"
    if path.exists():
        for r in csv.DictReader(path.open(encoding="utf-8")):
            if r["type"] == "DefinedTerm":
                p = json.loads(r["properties"])
                out[(p["bill"], p["name"].lower())] = p["definition_excerpt"]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--units", type=Path, default=UNITS / "sample_units.jsonl")
    parser.add_argument("--limit", type=int, default=None, help="first N units (test runs)")
    parser.add_argument("--concurrency", type=int, default=None, help="parallel requests (default: config)")
    parser.add_argument("--no-cache-read", action="store_true", help="call the model even if cached (timing tests)")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "taxonomy")
    args = parser.parse_args()

    llm = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
    ocfg, ucfg = llm["ollama"], llm["units"]
    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    client = OllamaClient(ocfg, llm["refuse_model_substrings"])
    info = client.check()
    concurrency = args.concurrency or ocfg["concurrency"]
    print(f"Ollama {info['server_version']}: {info['model']} ({info['parameters']}, {info['quantization']}), "
          f"num_ctx {ocfg['num_ctx']}, concurrency {concurrency}")

    clusters = tax["clusters"]
    cluster_codes = {c["code"] for c in clusters}
    topics_by_cluster = {c["code"]: [t for t in tax["topics"] if t["cluster"] == c["code"]] for c in clusters}
    other_by_cluster = {o["cluster"]: o for o in tax["other_codes"]}
    cache = DiskCache(ROOT / "data" / "cache" / "llm")
    key_base = {"prompt_version": llm["prompt_version"], "taxonomy_version": tax["version"],
                "provider": llm["provider"], "model": ocfg["model"]}
    definitions = load_definitions()

    # Cross-cutting cluster settings: p3 used a bare cluster code; p4 a dict that narrows the check.
    cc = ucfg.get("cross_cutting") or ({"cluster": ucfg["cross_cutting_cluster"]} if ucfg.get("cross_cutting_cluster") else {})
    cross, cross_topics, cross_max = cc.get("cluster"), set(cc.get("topics") or []), cc.get("max_labels")
    cross_requires = set(cc.get("require_categories") or [])
    lexicon = Lexicon.from_yaml(ROOT / "config" / "legal_effect_lexicon.yaml")

    def has_operative(u: dict) -> bool:
        """True if the section has operative wording (a duty, prohibition, authority, repeal, amendment)."""
        return any(m.category in cross_requires for m in lexicon.find(u["text"]))
    units = [json.loads(l) for l in args.units.open(encoding="utf-8")][: args.limit]
    titles = {r["bill"]: r["title"] for r in csv.DictReader((UNITS / "bill_set.csv").open(encoding="utf-8"))}

    stats = {"calls": 0, "cached": 0, "seconds": [], "prompt_tokens": 0, "output_tokens": 0, "warnings": [],
             "invalid_json_retries": 0}
    lock = threading.Lock()

    def call(stage: str, key_extra: dict, user: str, schema: dict, max_tokens: int) -> tuple[dict | None, bool]:
        """Cached schema-constrained call; one retry on invalid JSON. Returns (data, from_cache)."""
        key = DiskCache.key(stage=stage, **key_extra, **key_base)
        if not args.no_cache_read and (hit := cache.get(key)) is not None:
            with lock:
                stats["cached"] += 1
            return hit["data"], True
        for attempt in range(2):
            r = client.chat_json(C.SYSTEM, user, schema, max_tokens)
            with lock:
                stats["calls"] += 1
                stats["seconds"].append(r.seconds)
                stats["prompt_tokens"] += r.prompt_tokens
                stats["output_tokens"] += r.output_tokens
                stats["warnings"] += r.warnings
                if r.data is None:
                    stats["invalid_json_retries"] += 1
            if r.data is not None:
                break
        cache.put(key, {"data": r.data, "raw": r.raw, "at": utc_now(), **key_extra, **key_base, "stage": stage})
        return r.data, False

    def ctx_for(u: dict) -> dict:
        text = C.trim_section(u["text"], u["ai_spans"], ucfg["max_section_chars"], ucfg["window_chars"])
        defs = sorted(u["defined_terms_used"], key=lambda d: not d["ai_defined"])
        lines, used = [], 0
        for d in defs:
            ex = definitions.get((u["bill"], d["term"].lower()))
            if ex and used < ucfg["max_definition_chars"]:
                line = f"- {d['term']}: {ex}"[: ucfg["max_definition_chars"] - used]
                lines.append(line)
                used += len(line)
        return {"bill_title": titles.get(u["bill"], ""), "label": u["section"], "heading": u["heading"],
                "definitions": "\n".join(lines), "text": text}

    def stage1(u: dict, excluded: list[str] | None = None) -> dict:
        user, schema = C.stage1_prompt(ctx_for(u), clusters, ucfg["max_clusters"], excluded)
        key = {"text_sha256": u["text_sha256"], **({"excluded": sorted(excluded)} if excluded else {})}
        data, cached = call("stage1", key, user, schema, ocfg["max_output_tokens"]["stage1"])
        problems = C.check_stage1(data, cluster_codes, ucfg["max_clusters"])
        # p2: each cluster comes with a quote. Extra clusters need a verbatim quote to stay; the first
        # (main) cluster stays either way, so a misquote doesn't drop a qualifying section.
        chosen, dropped, seen = [], [], set()
        for k, c in enumerate(C.stage1_clusters(data) if data and data.get("qualifies") else []):
            if c["code"] in seen or c["code"] not in cluster_codes:
                continue
            seen.add(c["code"])
            ok = C.quote_ok(c.get("quote", ""), u["text"])
            (chosen if ok or k == 0 else dropped).append({"code": c["code"], "quote": c.get("quote", ""), "quote_ok": ok})
        return {"unit_id": u["unit_id"], "bill": u["bill"], "package_id": u["package_id"],
                "section": u["section"], "section_index": u["section_index"],
                "qualifies": bool(data and data.get("qualifies")) and not problems and bool(chosen),
                "clusters": [c["code"] for c in chosen][: ucfg["max_clusters"]],
                "cluster_quotes": chosen, "dropped_clusters": dropped, "excluded": excluded or [],
                "reason": (data or {}).get("reason", ""), "problems": problems, "cached": cached}

    def stage2(job: tuple[dict, str, str]) -> list[dict]:
        u, cl, via = job  # via: stage1 | cross_cutting | retry
        cluster = next(c for c in clusters if c["code"] == cl)
        if via == "cross_cutting" and cross_topics:
            # p4: narrowed check, only the procedural cross-cutting topics and no X99 code.
            topics, other, watch = [t for t in topics_by_cluster[cl] if t["code"] in cross_topics], None, []
        else:
            topics, other, watch = topics_by_cluster[cl], other_by_cluster[cl], C.watch_for_cluster(tax["watchlist"], cl)
        user, schema = C.stage2_prompt(ctx_for(u), cluster, topics, other, watch)
        key = {"text_sha256": u["text_sha256"], "cluster": cl}
        if via == "cross_cutting" and cross_topics:
            key["topics"] = sorted(cross_topics)  # a narrowed call must not share a full-cluster call's cache entry
        data, _ = call("stage2", key, user, schema, ocfg["max_output_tokens"]["stage2"])
        base = {"unit_id": u["unit_id"], "bill": u["bill"], "package_id": u["package_id"], "section": u["section"],
                "section_index": u["section_index"], "cluster": cl, "via": via, "model": ocfg["model"],
                "prompt_version": llm["prompt_version"], "taxonomy_version": tax["version"], "timestamp": utc_now()}
        if data is None:
            return [{**base, "code": "", "status": "review", "problems": ["invalid JSON after retry"]}]
        if data.get("fits_cluster") is False or not data.get("labels"):
            # Stage 2 disagrees with stage 1 about this cluster: no label, recorded for review.
            return [{**base, "code": "", "status": "no_topic",
                     "problems": ["stage 2 found no topic in this cluster (disagrees with stage 1)"]}]
        allowed = {t["code"] for t in topics} | ({other["code"]} if other else set())
        out, quotes_seen = [], set()
        for lab in C.strip_dupes(data.get("labels") or []):
            problems = []
            if lab.get("code") not in allowed:
                problems.append(f"code {lab.get('code')!r} not in cluster {cl}")
            if not C.quote_ok(lab.get("evidence_quote", ""), u["text"]):
                problems.append("evidence quote not found verbatim in section")
            q = C.normalize(lab.get("evidence_quote", ""))
            if q in quotes_seen:  # p3: one quote reused for several codes supports only the first
                problems.append("evidence quote reused for another code")
            quotes_seen.add(q)
            if lab.get("confidence") == "low":
                problems.append("low confidence")
            out.append({**base, **lab, "watchlist": [w for w in data.get("watchlist") or [] if w != "none"],
                        "status": "accepted" if not problems else "review", "problems": problems})
        return out or [{**base, "code": "", "status": "review", "problems": ["no labels returned"]}]

    t0 = time.perf_counter()
    with GpuMonitor() as gpu, ThreadPoolExecutor(max_workers=concurrency) as pool:
        s1 = list(pool.map(stage1, units))
        by_id = {u["unit_id"]: u for u in units}
        # p3/p4: qualifying units also get a check of the cross-cutting cluster (A). In p4 the check is
        # narrowed: only sections with operative wording, only the procedural topics, at most N labels.
        jobs = []
        for r in s1:
            if r["qualifies"]:
                jobs += [(by_id[r["unit_id"]], cl, "stage1") for cl in r["clusters"]]
                if cross and cross not in r["clusters"] and (not cross_requires or has_operative(by_id[r["unit_id"]])):
                    jobs.append((by_id[r["unit_id"]], cross, "cross_cutting"))
        labels = [lab for labs in pool.map(stage2, jobs) for lab in labs]
        if cross_max is not None:
            rank = {"high": 0, "medium": 1, "low": 2}
            by_unit: dict[str, list[dict]] = {}
            for lab in labels:
                if lab["via"] == "cross_cutting" and lab["status"] == "accepted":
                    by_unit.setdefault(lab["unit_id"], []).append(lab)
            for labs in by_unit.values():
                for lab in sorted(labs, key=lambda l: rank.get(l.get("confidence"), 3))[cross_max:]:
                    lab["status"] = "capped"
                    lab["problems"] = lab["problems"] + [f"cross-cutting cap: at most {cross_max} label(s) per unit"]

        # p3: if stage 2 found no topic in every cluster stage 1 chose, ask stage 1 again without them.
        retries = []
        if ucfg.get("stage1_retry"):
            for r in s1:
                rows = [l for l in labels if l["unit_id"] == r["unit_id"] and l["via"] == "stage1"]
                if r["qualifies"] and rows and all(l["status"] == "no_topic" for l in rows):
                    retries.append((by_id[r["unit_id"]], r["clusters"]))
        s1_retry = list(pool.map(lambda a: stage1(*a), retries))
        retry_jobs = [(by_id[r["unit_id"]], cl, "retry") for r in s1_retry if r["qualifies"]
                      for cl in r["clusters"] if cl != cross]
        labels += [lab for labs in pool.map(stage2, retry_jobs) for lab in labs]
        jobs += retry_jobs
        retry_by_id = {r["unit_id"]: r for r in s1_retry}
        for r in s1:
            r["retry"] = retry_by_id.get(r["unit_id"])
            # Clusters that ended with at least one label: what the graph records as assigned.
            r["final_clusters"] = sorted({l["cluster"] for l in labels
                                          if l["unit_id"] == r["unit_id"] and l["status"] not in ("no_topic", "capped")})
    wall = time.perf_counter() - t0
    loaded = client.loaded()

    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("stage1.jsonl", s1), ("labels.jsonl", labels),
                       ("accepted_labels.jsonl", [l for l in labels if l["status"] == "accepted"])):
        with (args.out / name).open("w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    secs = sorted(stats["seconds"])
    run = {
        "generated_at": utc_now(), "model": info, "num_ctx": ocfg["num_ctx"], "concurrency": concurrency,
        "units": len(units), "qualifying_units": sum(r["qualifies"] for r in s1),
        "stage2_calls_needed": len(jobs), "stage1_retries": len(retries),
        "cross_cutting_calls": sum(1 for j in jobs if j[2] == "cross_cutting"),
        "model_calls": stats["calls"], "cache_hits": stats["cached"],
        "wall_seconds": round(wall, 1),
        "seconds_per_call_mean": round(sum(secs) / len(secs), 2) if secs else None,
        "seconds_per_call_median": round(secs[len(secs) // 2], 2) if secs else None,
        "throughput_calls_per_min": round(60 * stats["calls"] / wall, 1) if wall and stats["calls"] else None,
        "prompt_tokens": stats["prompt_tokens"], "output_tokens": stats["output_tokens"],
        "peak_gpu_mib": gpu.peak, "ollama_loaded": [{"name": m["name"], "size_vram": m.get("size_vram"),
                                                       "context_length": m.get("context_length")} for m in loaded],
        "ctx_warnings": len(stats["warnings"]), "invalid_json_retries": stats["invalid_json_retries"],
        "labels": len(labels), "accepted": sum(l["status"] == "accepted" for l in labels),
    }
    (args.out / "run_stats.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: run[k] for k in ("units", "qualifying_units", "model_calls", "cache_hits", "wall_seconds",
                                           "seconds_per_call_mean", "throughput_calls_per_min", "peak_gpu_mib",
                                           "ctx_warnings", "labels", "accepted")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
