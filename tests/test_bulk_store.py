"""Tests for the immutable raw store used by the bulk downloader."""

from __future__ import annotations

import hashlib

from navigator.sources.bulk import RawStore, RemoteFile


def remote(name="BILLS-119hr23ih.xml"):
    return RemoteFile(name, f"https://www.govinfo.gov/bulkdata/BILLS/119/1/hr/{name}", 5, 1, "hr")


def test_save_records_hash_and_skips_on_reload(tmp_path):
    store = RawStore(tmp_path)
    f = remote()
    assert not store.has(f)

    rec = store.save(f, b"<a/>!", via="file")
    assert rec["sha256"] == hashlib.sha256(b"<a/>!").hexdigest()
    assert rec["path"] == "1/hr/BILLS-119hr23ih.xml"
    assert rec["retrieved_at"].endswith("Z")

    reloaded = RawStore(tmp_path)  # a rerun reads the manifest
    assert reloaded.has(f)


def test_existing_file_is_never_overwritten(tmp_path):
    f = remote()
    path = tmp_path / "1" / "hr" / f.name
    path.parent.mkdir(parents=True)
    path.write_bytes(b"original")  # left by an interrupted run, not in the manifest

    rec = RawStore(tmp_path).save(f, b"new content", via="zip:x.zip")
    assert path.read_bytes() == b"original"
    assert rec["via"] == "recovered"
    assert rec["sha256"] == hashlib.sha256(b"original").hexdigest()
