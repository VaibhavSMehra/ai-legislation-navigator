"""The one loader for bill records (data/bills/*.json, schema bill-json/1).

Any source (our GovInfo export now, a LegiScan adapter later) must produce this format; the
graph builder only ever sees what this loader returns. It checks the schema version and the
fields the graph needs, and reports which jurisdictions are present: queries and the UI use
that, never a hardcoded list.
"""

from __future__ import annotations

import json
from pathlib import Path

SCHEMA_VERSIONS = {"bill-json/1"}
BILL_FIELDS = ("id", "jurisdiction", "session", "chamber", "bill_type", "number", "version", "version_id",
               "bill", "title", "urls", "source", "sections")
SECTION_FIELDS = ("id", "label", "heading", "text", "sentences", "ai_terms", "labels", "on_boundary")


class BillFormatError(ValueError):
    pass


def validate(rec: dict, where: str) -> dict:
    if rec.get("schema_version") not in SCHEMA_VERSIONS:
        raise BillFormatError(f"{where}: unsupported schema_version {rec.get('schema_version')!r}")
    missing = [f for f in BILL_FIELDS if f not in rec]
    if missing:
        raise BillFormatError(f"{where}: missing {missing}")
    for s in rec["sections"]:
        miss = [f for f in SECTION_FIELDS if f not in s]
        if miss:
            raise BillFormatError(f"{where} {s.get('id')}: section missing {miss}")
        if not s["id"].startswith(rec["id"] + "/"):
            raise BillFormatError(f"{where}: section id {s['id']} is not under bill id {rec['id']}")
    return rec


def load_bills(directory: Path) -> list[dict]:
    """All bill records in a directory, validated, in file-name order."""
    return [validate(json.loads(p.read_text(encoding="utf-8")), p.name) for p in sorted(directory.glob("*.json"))]


def jurisdictions(bills: list[dict]) -> list[str]:
    return sorted({b["jurisdiction"] for b in bills})
