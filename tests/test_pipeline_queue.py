"""Pipeline step 4: screening, the classification queue, the worker, and version handling.

The model is never called: fake classifiers count the calls they would make, and the real
UnitClassifier is checked against a pre-filled cache with a made-up mini taxonomy (the AAA
taxonomy is confidential and isn't used here).
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from navigator.llm.cache import DiskCache
from navigator.llm.runner import CacheMiss, UnitClassifier
from navigator.pipeline import worker
from navigator.pipeline.process import Processor
from navigator.pipeline.sources.base import sha256
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore
from navigator.tagging.units import UnitRules

ROOT = Path(__file__).resolve().parents[1]
AI_1 = ("SEC. 2. A deployer of an artificial intelligence system shall disclose to each consumer that a "
        "decision about the consumer was made by the system.")
AI_2 = "SEC. 3. A developer shall not deploy an automated decision system that results in algorithmic discrimination."
PLAIN = "SEC. 4. This Act takes effect 90 days after the date of enactment."


def record(texts: list[str], version: str = "introduced", doc: int = 1) -> dict:
    secs = [{"id": f"us-ca/2025-2026/ab/9/sec-{k + 2}", "source_ref": f"doc/{doc}#{k}", "label": f"Sec. {k + 2}",
             "heading": "", "section_index": k, "chars": len(t), "text": t, "text_sha256": sha256(t)}
            for k, t in enumerate(texts)]
    vid = f"us-ca/2025-2026/ab/9/v/{doc}"
    return {"id": "us-ca/2025-2026/ab/9", "jurisdiction": "US-CA", "session": "2025-2026", "chamber": "Assembly",
            "bill_type": "ab", "number": 9, "version": version, "version_id": vid, "bill": "AB9",
            "title": "Automated decisions.", "introduced_date": "2026-01-05", "latest_action": {"date": "", "text": ""},
            "sponsors": [], "committees": [], "urls": {},
            "source": {"name": "test", "retrieved_at": "2026-10-30T02:00:00Z", "content_hash": "sha256:x"},
            "versions": [{"version": version, "version_id": vid, "date": "2026-01-05", "source_url": "", "content_hash": "sha256:x"}],
            "sections": secs}


class FakeClassifier:
    """Counts the model calls a classification would make; `cached` texts cost none."""

    def __init__(self, cached=(), fail=False, clock=None, minutes_per_call=0.0):
        self.stats = {"calls": 0}
        self.cached, self.fail, self.clock, self.per = set(cached), fail, clock, minutes_per_call
        self.context = None
        self.seen = []

    def classify(self, u):
        if u["text_sha256"] not in self.cached:
            if self.fail:
                raise RuntimeError("model unavailable")
            self.stats["calls"] += 2  # stage 1 + stage 2
            if self.clock:
                self.clock.now += self.per * 60
        self.seen.append(u["unit_id"])
        s1 = {"qualifies": True, "clusters": ["Q"], "final_clusters": ["Q"]}
        return s1, [{"code": "Q01", "cluster": "Q", "status": "accepted", "confidence": "high", "legal_effect": "requires",
                     "evidence_quote": u["text"][8:60], "via": "stage1", "model": "fake", "problems": []}]


class CacheOnly(FakeClassifier):
    def classify(self, u):
        if u["text_sha256"] not in self.cached:
            raise CacheMiss(u["unit_id"])
        return super().classify(u)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture(scope="module")
def rules():
    return UnitRules()


@pytest.fixture()
def env(tmp_path, rules):
    st = State(tmp_path / "state.db")
    store = RecordStore(tmp_path / "records")
    yield st, store, rules
    st.close()


def test_screen_keeps_only_ai_sections_and_queues_them(env):
    st, store, rules = env
    out, res = Processor(st, store, rules).process(record([AI_1, AI_2, PLAIN]))
    assert [s["label"] for s in out["sections"]] == ["Sec. 2", "Sec. 3"] and res.ai_sections == 2
    assert res.new == 2 and res.queued == 2 and st.queue_counts() == {"pending": 2}
    assert all(s["change"] == "new" and not s["classified"] and s["ai_terms"] for s in out["sections"])
    assert "provisions" not in store.load(out["id"]) and out["section_count"] == 3


def test_worker_drains_then_unchanged_sections_make_zero_model_calls(env):
    st, store, rules = env
    Processor(st, store, rules).process(record([AI_1, AI_2, PLAIN]))
    clf = FakeClassifier()
    r = worker.drain(st, store, clf)
    assert (r["done"], r["model_calls"], r["pending_left"]) == (2, 4, 0)
    saved = store.load("us-ca/2025-2026/ab/9")
    assert all(s["classified"] and s["labels"][0]["code"] == "Q01" for s in saved["sections"])
    # The same text again (a re-fetch, or a new version that doesn't touch these sections).
    out, res = Processor(st, store, rules).process(record([AI_1, AI_2, PLAIN], version="amended", doc=2))
    assert res.new_version and (res.unchanged, res.queued, res.changed) == (2, 0, 0)
    assert all(s["change"] == "unchanged" and s["labels"][0]["code"] == "Q01" for s in out["sections"])
    clf2 = FakeClassifier()
    assert worker.drain(st, store, clf2)["model_calls"] == 0 and clf2.seen == []


def test_a_changed_section_is_requeued_and_flagged(env):
    st, store, rules = env
    Processor(st, store, rules).process(record([AI_1, AI_2]))
    worker.drain(st, store, FakeClassifier())
    edited = AI_2.replace("shall not deploy", "shall not sell or deploy")
    out, res = Processor(st, store, rules).process(record([AI_1, edited], version="amended", doc=2))
    changed = next(s for s in out["sections"] if s["label"] == "Sec. 3")
    kept = next(s for s in out["sections"] if s["label"] == "Sec. 2")
    assert res.changed_sections == [changed["id"]] and changed["change"] == "changed"
    assert changed["previous_sha256"] == sha256(AI_2) and not changed["classified"]
    assert kept["change"] == "unchanged" and kept["classified"]
    assert out["version_id"].endswith("/v/2") and out["pipeline"]["changed_sections"] == [changed["id"]]
    clf = FakeClassifier()
    r = worker.drain(st, store, clf)
    assert r["done"] == 1 and r["model_calls"] == 2 and clf.seen == [changed["id"]]


def test_cached_labels_are_reused_with_no_model_call(env):
    st, store, rules = env
    clf = CacheOnly(cached={sha256(AI_1), sha256(AI_2)})
    out, res = Processor(st, store, rules, classifier=clf).process(record([AI_1, AI_2]))
    assert res.from_cache == 2 and res.queued == 0 and clf.stats["calls"] == 0
    assert st.queue_counts() == {"done": 2} and all(s["classified"] for s in out["sections"])


def test_max_llm_minutes_stops_cleanly_and_resumes(env):
    st, store, rules = env
    texts = [AI_1, AI_2, AI_1.replace("each consumer", "each applicant"), AI_2.replace("developer", "deployer")]
    Processor(st, store, rules).process(record(texts))
    clock = Clock()
    first = worker.drain(st, store, FakeClassifier(clock=clock, minutes_per_call=10), max_minutes=15, clock=clock)
    assert first["stopped_for_time"] and first["done"] == 2 and first["pending_left"] == 2
    second = worker.drain(st, store, FakeClassifier())
    assert second["done"] == 2 and second["pending_left"] == 0


def test_failures_are_retried_then_marked_failed(env):
    st, store, rules = env
    Processor(st, store, rules).process(record([AI_1]))
    for attempt in range(1, worker.MAX_ATTEMPTS + 1):
        r = worker.drain(st, store, FakeClassifier(fail=True))
        assert r["failures"][0]["attempt"] == attempt
    assert st.queue_counts() == {"failed": 1} and worker.drain(st, store, FakeClassifier())["done"] == 0


def test_a_superseded_queue_row_is_not_classified(env):
    st, store, rules = env
    Processor(st, store, rules).process(record([AI_1]))
    st.db.execute("UPDATE queue SET text_sha256 = 'old'")
    st.db.commit()
    r = worker.drain(st, store, FakeClassifier())
    assert r["stale"] == 1 and r["done"] == 0


# The real classifier against a pre-filled cache -------------------------------------------------

TAX = {"version": "test", "clusters": [{"code": "Q", "title": "Test cluster", "description": "made up"}],
       "topics": [{"code": "Q01", "cluster": "Q", "title": "Disclosure", "definition": "d", "includes": "i", "boundary": "b"}],
       "other_codes": [{"code": "Q99", "cluster": "Q", "title": "Other"}], "watchlist": []}


class NoModel:
    def chat_json(self, *a, **k):
        raise AssertionError("the model must not be called")


def test_unit_classifier_labels_from_cache_and_raises_cache_miss(tmp_path):
    llm = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
    llm = copy.deepcopy(llm)
    llm["units"].pop("cross_cutting", None)
    llm["units"].pop("cross_cutting_cluster", None)
    cache = DiskCache(tmp_path / "cache")
    clf = UnitClassifier(llm, TAX, NoModel(), cache, cache_only=True)
    u = {"unit_id": "u", "bill": "AB9", "package_id": "p", "section": "Sec. 2", "section_index": 0, "heading": "",
         "text": AI_1, "text_sha256": sha256(AI_1), "ai_spans": [], "defined_terms_used": []}
    with pytest.raises(CacheMiss):
        clf.classify(u)
    quote = "shall disclose to each consumer that a decision"
    cache.put(DiskCache.key(stage="stage1", text_sha256=u["text_sha256"], **clf.key_base),
              {"data": {"qualifies": True, "reason": "r", "main_cluster": "Q", "main_quote": quote, "extra_clusters": []}})
    cache.put(DiskCache.key(stage="stage2", text_sha256=u["text_sha256"], cluster="Q", **clf.key_base),
              {"data": {"fits_cluster": True, "watchlist": [], "labels": [
                  {"code": "Q01", "evidence_quote": quote, "confidence": "high", "legal_effect": "requires"}]}})
    s1, labels = clf.classify(u)
    assert s1["qualifies"] and [(l["code"], l["status"]) for l in labels] == [("Q01", "accepted")]
    assert clf.stats["calls"] == 0 and clf.stats["cached"] == 2


def test_spread_order_takes_bills_round_robin_across_states():
    from navigator.pipeline.worker import priority_key
    rows = [{"bill_key": k, "unit_id": f"{k}#{i}"} for k in ("us-ny/1/a/1", "us-ny/1/a/2", "us-ny/1/a/3", "us-ks/1/hb/1",
                                                            "us-ca/1/sb/1", "us-ca/1/sb/2") for i in (0, 1)]
    order = [r["bill_key"] for r in sorted(rows, key=priority_key(["CA", "NY"], rows))]
    bills = list(dict.fromkeys(order))
    assert bills == ["us-ca/1/sb/1", "us-ny/1/a/1", "us-ks/1/hb/1", "us-ca/1/sb/2", "us-ny/1/a/2", "us-ny/1/a/3"]
    big = rows + [{"bill_key": "us-ny/1/a/0", "unit_id": f"big#{i}"} for i in range(9)]  # an omnibus bill: last in NY
    assert list(dict.fromkeys(r["bill_key"] for r in sorted(big, key=priority_key([], big))))[-1] == "us-ny/1/a/0"
    assert order[:2] == ["us-ca/1/sb/1", "us-ca/1/sb/1"]  # a bill's sections stay together
    plain = [r["bill_key"] for r in sorted(rows, key=priority_key(["CA", "NY"]))]
    assert list(dict.fromkeys(plain))[:2] == ["us-ca/1/sb/1", "us-ca/1/sb/2"]  # without rows: unchanged


def test_spread_order_puts_core_bills_of_every_state_before_passing_mentions():
    from navigator.pipeline.worker import priority_key
    rows = [{"bill_key": k, "unit_id": k} for k in ("us-ny/1/a/1", "us-ny/1/a/2", "us-ks/1/hb/1", "us-ks/1/hb/2")]
    tiers = {"us-ny/1/a/1": "passing mention", "us-ny/1/a/2": "core AI bill",
             "us-ks/1/hb/1": "core AI bill", "us-ks/1/hb/2": "needs review"}
    order = [r["bill_key"] for r in sorted(rows, key=priority_key([], rows, tiers))]
    assert order[:2] == ["us-ks/1/hb/1", "us-ny/1/a/2"] and set(order[2:]) == {"us-ny/1/a/1", "us-ks/1/hb/2"}
