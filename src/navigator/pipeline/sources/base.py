"""The interface every pipeline source implements.

  changes(since)    what changed since a UTC timestamp: [{bill_key, change_token, version_hint}].
                    bill_key is the bill's id ("us-fed/119/hr/9715"), so bills stay keyed on
                    (jurisdiction, session, type, number). change_token is whatever the source
                    offers to tell versions apart (GovInfo lastModified, LegiScan change_hash);
                    version_hint names the text version when the listing says (e.g. "ih").
  fetch(bill_key)   the bill record, built in memory, in the shape data/bills/*.json uses:
                    metadata, the latest text version (version, version_id, sections with text
                    and text_sha256), its version history, urls, and source {name, retrieved_at,
                    content_hash, ...}. Classification fields (labels, ai_terms, ...) are added
                    later by the pipeline, not by the source.

  versions          every text version the source lists, oldest first: {version, version_id,
                    date, source_url, content_hash}. The last one is the version whose sections
                    the record carries; content_hash is None for versions not fetched.

`validate_record` checks that shape, so a connector that drifts fails loudly in tests.
"""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from typing import TypedDict

# Fields a fetched record must carry (a subset of data/bills/*.json; the rest is added downstream).
RECORD_FIELDS = ("id", "jurisdiction", "session", "chamber", "bill_type", "number", "version", "version_id",
                 "bill", "title", "introduced_date", "latest_action", "sponsors", "committees", "urls",
                 "source", "sections", "versions")
SOURCE_FIELDS = ("name", "retrieved_at", "content_hash")
SECTION_FIELDS = ("id", "label", "heading", "section_index", "text", "text_sha256")
VERSION_FIELDS = ("version", "version_id", "date", "source_url", "content_hash")


class Change(TypedDict):
    bill_key: str
    change_token: str | None
    version_hint: str | None


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record_hash(rec: dict) -> str:
    """Hash of everything a record says except when it was retrieved: a status change (new latest
    action, sponsor) changes it as much as new text does, and re-fetching the same bill doesn't."""
    body = {**rec, "source": {k: v for k, v in (rec.get("source") or {}).items() if k != "retrieved_at"}}
    return "sha256:" + sha256(json.dumps(body, sort_keys=True, ensure_ascii=False))


def validate_record(rec: dict) -> list[str]:
    """Problems with a fetched record ([] when it has the expected shape)."""
    problems = [f"missing {k}" for k in RECORD_FIELDS if k not in rec]
    src = rec.get("source") or {}
    problems += [f"missing source.{k}" for k in SOURCE_FIELDS if not src.get(k)]
    for i, s in enumerate(rec.get("sections") or []):
        problems += [f"section {i}: missing {k}" for k in SECTION_FIELDS if k not in s]
        if "text" in s and "text_sha256" in s and sha256(s["text"]) != s["text_sha256"]:
            problems.append(f"section {i}: text_sha256 doesn't match its text")
    if not rec.get("sections"):
        problems.append("no sections")
    versions = rec.get("versions") or []
    for i, v in enumerate(versions):
        problems += [f"version {i}: missing {k}" for k in VERSION_FIELDS if k not in v]
    if "versions" in rec and not versions:
        problems.append("no versions")
    elif versions:
        if versions[-1].get("version_id") != rec.get("version_id"):
            problems.append("the last version isn't the one the record carries")
        if versions[-1].get("content_hash") != src.get("content_hash"):
            problems.append("the last version's content_hash doesn't match source.content_hash")
        dates = [v.get("date") or "" for v in versions]
        if dates != sorted(dates):
            problems.append("versions aren't oldest first")
    return problems


class OutOfScope(LookupError):
    """fetch() found the bill is outside what this source ingests (another state, the U.S.
    Congress for a state source). The run records it as seen and skips it from then on."""


class Source(ABC):
    """A legislation source the pipeline can ask what changed and fetch bills from."""

    name: str = ""

    @abstractmethod
    def changes(self, since: str | None) -> list[Change]:
        """Bills changed since `since` (UTC ISO 8601; None means the source's default window)."""

    @abstractmethod
    def fetch(self, bill_key: str) -> dict:
        """The bill record for `bill_key`, built in memory (never written to data/raw/)."""

    @staticmethod
    def saved_token(rec: dict) -> str | None:
        """The change token a saved record was fetched under, read from the record itself, for
        records saved before the pipeline noted it (pipeline.change_token). None: unknown."""
        return None
