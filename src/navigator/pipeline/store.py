"""The latest processed record of each bill (data/pipeline/records/, gitignored).

A processed record is the bill record the source fetched, reduced to its AI sections, with each
section's screening fields, labels, extraction and change flag (data/bills/*.json shape plus the
pipeline fields). It is what the next version of the bill is compared with, and what the graph is
built from (step 5). These are processed outputs: the pipeline writes no raw downloads.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ROOT = ROOT / "data" / "pipeline" / "records"


class RecordStore:
    def __init__(self, root: Path | str = DEFAULT_ROOT) -> None:
        self.root = Path(root)

    def path(self, bill_id: str) -> Path:
        return self.root / (bill_id.replace("/", "__") + ".json")

    def load(self, bill_id: str) -> dict | None:
        p = self.path(bill_id)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def save(self, rec: dict) -> None:
        p = self.path(rec["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(p)  # atomic: a reader never sees half a record

    def all(self) -> list[dict]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.root.glob("*.json"))]
