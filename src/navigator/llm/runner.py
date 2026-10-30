"""The two-stage classifier as a reusable object (moved out of scripts/classify_units.py so the
pipeline worker runs exactly the same logic and hits the same cache entries).

  stage1(unit)          qualifies? which clusters (main first), each with a verified quote
  stage2((unit, c, via)) labels for one cluster; via = stage1 | cross_cutting | retry
  classify_all(units)   stage 1 for all, stage 2 per chosen cluster plus the narrowed
                        cross-cutting check, the cross-cutting cap, and the stage-1 retry when
                        stage 2 found no topic anywhere (prompt versions p2-p4, config/llm.yaml)

Cache keys are unchanged: a section's text_sha256, stage, cluster (and the narrowed topics),
prompt version, taxonomy version, provider and model. With cache_only=True a call that isn't
cached raises CacheMiss instead of reaching the model, so the pipeline can label a section from
cache with no model call and queue it otherwise.

The taxonomy is confidential: it goes only into prompts for the local model.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from navigator.llm import classify as C
from navigator.llm.cache import DiskCache


class CacheMiss(LookupError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class UnitClassifier:
    """`client` needs chat_json(system, user, schema, max_tokens) -> result with .data .raw
    .seconds .prompt_tokens .output_tokens .warnings (navigator.llm.ollama_client.OllamaClient).
    `context(unit) -> {bill_title, definitions}` supplies the bill title and definition excerpts."""

    def __init__(self, llm_cfg: dict, taxonomy: dict, client, cache: DiskCache, context=None,
                 cache_read: bool = True, cache_only: bool = False, lexicon=None) -> None:
        self.llm, self.tax, self.client, self.cache = llm_cfg, taxonomy, client, cache
        self.ocfg, self.ucfg = llm_cfg["ollama"], llm_cfg["units"]
        self.context = context or (lambda u: {"bill_title": "", "definitions": ""})
        self.cache_read, self.cache_only = cache_read, cache_only
        self.clusters = taxonomy["clusters"]
        self.cluster_codes = {c["code"] for c in self.clusters}
        self.topics_by_cluster = {c["code"]: [t for t in taxonomy["topics"] if t["cluster"] == c["code"]]
                                  for c in self.clusters}
        self.other_by_cluster = {o["cluster"]: o for o in taxonomy["other_codes"]}
        self.key_base = {"prompt_version": llm_cfg["prompt_version"], "taxonomy_version": taxonomy["version"],
                         "provider": llm_cfg["provider"], "model": self.ocfg["model"]}
        # Cross-cutting cluster settings: p3 used a bare cluster code; p4 a dict that narrows the check.
        u = self.ucfg
        cc = u.get("cross_cutting") or ({"cluster": u["cross_cutting_cluster"]} if u.get("cross_cutting_cluster") else {})
        self.cross, self.cross_topics, self.cross_max = cc.get("cluster"), set(cc.get("topics") or []), cc.get("max_labels")
        self.cross_requires = set(cc.get("require_categories") or [])
        self.lexicon = lexicon
        self.stats = {"calls": 0, "cached": 0, "seconds": [], "prompt_tokens": 0, "output_tokens": 0, "warnings": [],
                      "invalid_json_retries": 0}
        self._lock = threading.Lock()

    def has_operative(self, u: dict) -> bool:
        """True if the section has operative wording (a duty, prohibition, authority, repeal, amendment)."""
        return any(m.category in self.cross_requires for m in self.lexicon.find(u["text"]))

    def call(self, stage: str, key_extra: dict, user: str, schema: dict, max_tokens: int) -> tuple[dict | None, bool]:
        """Cached schema-constrained call; one retry on invalid JSON. Returns (data, from_cache)."""
        key = DiskCache.key(stage=stage, **key_extra, **self.key_base)
        if self.cache_read and (hit := self.cache.get(key)) is not None:
            with self._lock:
                self.stats["cached"] += 1
            return hit["data"], True
        if self.cache_only:
            raise CacheMiss(f"{stage} {key_extra}")
        r = None
        for _ in range(2):
            r = self.client.chat_json(C.SYSTEM, user, schema, max_tokens)
            with self._lock:
                self.stats["calls"] += 1
                self.stats["seconds"].append(r.seconds)
                self.stats["prompt_tokens"] += r.prompt_tokens
                self.stats["output_tokens"] += r.output_tokens
                self.stats["warnings"] += r.warnings
                if r.data is None:
                    self.stats["invalid_json_retries"] += 1
            if r.data is not None:
                break
        self.cache.put(key, {"data": r.data, "raw": r.raw, "at": utc_now(), **key_extra, **self.key_base, "stage": stage})
        return r.data, False

    def ctx_for(self, u: dict) -> dict:
        text = C.trim_section(u["text"], u["ai_spans"], self.ucfg["max_section_chars"], self.ucfg["window_chars"])
        return {**self.context(u), "label": u["section"], "heading": u["heading"], "text": text}

    def stage1(self, u: dict, excluded: list[str] | None = None) -> dict:
        user, schema = C.stage1_prompt(self.ctx_for(u), self.clusters, self.ucfg["max_clusters"], excluded)
        key = {"text_sha256": u["text_sha256"], **({"excluded": sorted(excluded)} if excluded else {})}
        data, cached = self.call("stage1", key, user, schema, self.ocfg["max_output_tokens"]["stage1"])
        problems = C.check_stage1(data, self.cluster_codes, self.ucfg["max_clusters"])
        # p2: each cluster comes with a quote. Extra clusters need a verbatim quote to stay; the first
        # (main) cluster stays either way, so a misquote doesn't drop a qualifying section.
        chosen, dropped, seen = [], [], set()
        for k, c in enumerate(C.stage1_clusters(data) if data and data.get("qualifies") else []):
            if c["code"] in seen or c["code"] not in self.cluster_codes:
                continue
            seen.add(c["code"])
            ok = C.quote_ok(c.get("quote", ""), u["text"])
            (chosen if ok or k == 0 else dropped).append({"code": c["code"], "quote": c.get("quote", ""), "quote_ok": ok})
        return {"unit_id": u["unit_id"], "bill": u["bill"], "package_id": u["package_id"],
                "section": u["section"], "section_index": u["section_index"],
                "qualifies": bool(data and data.get("qualifies")) and not problems and bool(chosen),
                "clusters": [c["code"] for c in chosen][: self.ucfg["max_clusters"]],
                "cluster_quotes": chosen, "dropped_clusters": dropped, "excluded": excluded or [],
                "reason": (data or {}).get("reason", ""), "problems": problems, "cached": cached}

    def stage2(self, job: tuple[dict, str, str]) -> list[dict]:
        u, cl, via = job  # via: stage1 | cross_cutting | retry
        cluster = next(c for c in self.clusters if c["code"] == cl)
        if via == "cross_cutting" and self.cross_topics:
            # p4: narrowed check, only the procedural cross-cutting topics and no X99 code.
            topics, other, watch = [t for t in self.topics_by_cluster[cl] if t["code"] in self.cross_topics], None, []
        else:
            topics, other = self.topics_by_cluster[cl], self.other_by_cluster[cl]
            watch = C.watch_for_cluster(self.tax["watchlist"], cl)
        user, schema = C.stage2_prompt(self.ctx_for(u), cluster, topics, other, watch)
        key = {"text_sha256": u["text_sha256"], "cluster": cl}
        if via == "cross_cutting" and self.cross_topics:
            key["topics"] = sorted(self.cross_topics)  # a narrowed call must not share a full-cluster call's cache entry
        data, _ = self.call("stage2", key, user, schema, self.ocfg["max_output_tokens"]["stage2"])
        base = {"unit_id": u["unit_id"], "bill": u["bill"], "package_id": u["package_id"], "section": u["section"],
                "section_index": u["section_index"], "cluster": cl, "via": via, "model": self.ocfg["model"],
                "prompt_version": self.llm["prompt_version"], "taxonomy_version": self.tax["version"], "timestamp": utc_now()}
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

    def classify_all(self, units: list[dict], concurrency: int = 1) -> tuple[list[dict], list[dict], list[tuple]]:
        """(stage-1 rows, labels, stage-2 jobs) for `units`, as classify_units.py writes them."""
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            s1 = list(pool.map(self.stage1, units))
            by_id = {u["unit_id"]: u for u in units}
            # p3/p4: qualifying units also get a check of the cross-cutting cluster (A). In p4 the check is
            # narrowed: only sections with operative wording, only the procedural topics, at most N labels.
            jobs = []
            for r in s1:
                if r["qualifies"]:
                    jobs += [(by_id[r["unit_id"]], cl, "stage1") for cl in r["clusters"]]
                    if self.cross and self.cross not in r["clusters"] and (
                            not self.cross_requires or self.has_operative(by_id[r["unit_id"]])):
                        jobs.append((by_id[r["unit_id"]], self.cross, "cross_cutting"))
            labels = [lab for labs in pool.map(self.stage2, jobs) for lab in labs]
            if self.cross_max is not None:
                rank = {"high": 0, "medium": 1, "low": 2}
                by_unit: dict[str, list[dict]] = {}
                for lab in labels:
                    if lab["via"] == "cross_cutting" and lab["status"] == "accepted":
                        by_unit.setdefault(lab["unit_id"], []).append(lab)
                for labs in by_unit.values():
                    for lab in sorted(labs, key=lambda l: rank.get(l.get("confidence"), 3))[self.cross_max:]:
                        lab["status"] = "capped"
                        lab["problems"] = lab["problems"] + [f"cross-cutting cap: at most {self.cross_max} label(s) per unit"]

            # p3: if stage 2 found no topic in every cluster stage 1 chose, ask stage 1 again without them.
            retries = []
            if self.ucfg.get("stage1_retry"):
                for r in s1:
                    rows = [l for l in labels if l["unit_id"] == r["unit_id"] and l["via"] == "stage1"]
                    if r["qualifies"] and rows and all(l["status"] == "no_topic" for l in rows):
                        retries.append((by_id[r["unit_id"]], r["clusters"]))
            s1_retry = list(pool.map(lambda a: self.stage1(*a), retries))
            retry_jobs = [(by_id[r["unit_id"]], cl, "retry") for r in s1_retry if r["qualifies"]
                          for cl in r["clusters"] if cl != self.cross]
            labels += [lab for labs in pool.map(self.stage2, retry_jobs) for lab in labs]
            jobs += retry_jobs
            retry_by_id = {r["unit_id"]: r for r in s1_retry}
            for r in s1:
                r["retry"] = retry_by_id.get(r["unit_id"])
                # Clusters that ended with at least one label: what the graph records as assigned.
                r["final_clusters"] = sorted({l["cluster"] for l in labels
                                              if l["unit_id"] == r["unit_id"] and l["status"] not in ("no_topic", "capped")})
        self.last_retries = len(retries)
        return s1, labels, jobs

    def classify(self, unit: dict) -> tuple[dict, list[dict]]:
        """One unit: (its stage-1 row, its labels)."""
        s1, labels, _ = self.classify_all([unit])
        return s1[0], labels
