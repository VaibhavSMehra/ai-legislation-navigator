"""Re-splitting LegiScan state bills that the first load saved as one block (sources/refetch.py)."""

from __future__ import annotations

import base64

import pytest

from navigator.pipeline import ingest
from navigator.pipeline.sources import refetch as R
from navigator.pipeline.sources.base import validate_record
from navigator.pipeline.state import State
from navigator.pipeline.store import RecordStore

TEXT = ("AN ACT concerning artificial intelligence.\n"
        "Section 1. Definitions. As used in this act, \"artificial intelligence\" means a machine-based system.\n"
        "Section 2. A deployer of an artificial intelligence system shall disclose its use to consumers.\n"
        "Section 3. This act takes effect immediately.\n")


class FakeClient:
    def __init__(self):
        self.calls = 0

    def bill_text(self, doc_id):
        self.calls += 1
        return {"doc": base64.b64encode(f"<html><body><pre>{TEXT}</pre></body></html>".encode()).decode(),
                "mime": "text/html", "doc_id": doc_id}


def stale(bill_id="us-ny/2025-2026/a/1", doc_id=77, sections=None, section_count=1, name="legiscan"):
    return {"schema_version": "bill-json/1", "id": bill_id, "jurisdiction": "US-NY", "session": "2025-2026",
            "chamber": "Assembly", "bill_type": "a", "bill_type_label": "a", "number": 1, "version": "introduced",
            "version_id": f"{bill_id}/v/{doc_id}", "bill": "A1", "title": "Artificial intelligence disclosure",
            "description": "", "introduced_date": "2025-01-08", "latest_action": {"date": "2025-01-08", "text": "referred"},
            "status": 1, "status_date": "2025-01-08", "sponsors": ["A. Member"], "cosponsor_count": 0,
            "committees": [], "companions": [], "companion_ids": [], "urls": {"official": "https://example.org"},
            "source": {"name": name, "credit": "Data from LegiScan", "license": "CC BY 4.0",
                       "bill_text": f"LegiScan getBillText doc_id {doc_id}", "bill_id": 5, "change_hash": "abc",
                       "retrieved_at": "2026-11-01T00:00:00Z", "content_hash": "sha256:old"},
            "versions": [{"version": "introduced", "version_id": f"{bill_id}/v/{doc_id}", "date": "2025-01-08",
                          "source_url": "", "content_hash": "sha256:old", "doc_id": doc_id, "mime": "text/html"}],
            "sections": sections or [], "tier": "core AI bill", "section_count": section_count,
            "pipeline": {"processed_at": "2026-11-01T00:00:00Z"}, "summary": {"text": "x"}}


@pytest.fixture()
def env(tmp_path):
    store = RecordStore(tmp_path / "records")
    with State(tmp_path / "state.db") as st:
        yield store, st, tmp_path / "texts"


def test_only_one_block_legiscan_state_records_are_listed(env):
    store, st, cache = env
    store.save(stale())
    store.save(stale("us-ny/2025-2026/a/2", section_count=4))                       # split fine, no AI
    store.save(stale("us-ny/2025-2026/a/3", sections=[{"id": "s"}]))                # has AI sections
    store.save(stale("us-ny/2025-2026/a/4", name="openstates"))                     # not LegiScan
    src = R.RefetchSource(FakeClient(), store, cache)
    ch = src.changes(None)
    assert [c["bill_key"] for c in ch] == ["us-ny/2025-2026/a/1"]
    assert ch[0]["change_token"] == "resplit:abc"
    assert R.RefetchSource(FakeClient(), store, cache, states=["NJ"]).changes(None) == []


def test_fetch_resplits_with_todays_rules_and_caches_the_text(env):
    store, st, cache = env
    store.save(stale())
    client = FakeClient()
    src = R.RefetchSource(client, store, cache)
    rec = src.fetch("us-ny/2025-2026/a/1")
    assert validate_record(rec) == []
    assert [s["label"] for s in rec["sections"]] == ["Preamble", "Sec. 1", "Sec. 2", "Sec. 3"]
    assert "tier" not in rec and "summary" not in rec and rec["title"] == "Artificial intelligence disclosure"
    assert rec["source"]["change_hash"] == "abc" and rec["source"]["content_hash"] != "sha256:old"
    assert (cache / "77.json").exists() and client.calls == 1
    src.fetch("us-ny/2025-2026/a/1")
    assert client.calls == 1  # the second fetch reads the cache: no query


def test_collect_then_restore_tokens(env):
    store, st, cache = env
    store.save(stale())
    src = R.RefetchSource(FakeClient(), store, cache)
    c = ingest.collect(src, st, store=store)
    assert len(c.changed) == 1
    ingest.mark_seen(st, "refetch", c.changed[0])
    assert ingest.collect(R.RefetchSource(FakeClient(), store, cache), st, store=store).skipped == 1  # once only
    assert R.restore_tokens(st, store) == 1
    assert st.bill("us-ny/2025-2026/a/1")["change_token"] == "abc"  # the nightly LegiScan check sees it unchanged
    assert st.bill("us-ny/2025-2026/a/1")["source"] == "legiscan"
