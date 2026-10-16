"""GovInfo bulk data client for the BILLS collection (govinfo.gov/bulkdata).

Layout: /bulkdata/BILLS/{congress}/{session}/{type}/BILLS-{congress}{type}{number}{version}.xml
Each type folder also holds one zip of all its XML files (BILLS-{congress}-{session}-{type}.zip).
Folder listings come back as JSON when requested under /bulkdata/json/ with
`Accept: application/json`; each file entry includes its name, link, and size.

Bulk data needs no API key.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from navigator.sources.http import HttpClient

BULK_ROOT = "https://www.govinfo.gov/bulkdata"
BILL_TYPES = ["hr", "s", "hjres", "sjres", "hconres", "sconres", "hres", "sres"]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class RemoteFile:
    name: str  # e.g. BILLS-119hr23ih.xml
    url: str
    size: int
    session: int | None  # None for collections without session folders (BILLSTATUS)
    bill_type: str

    @property
    def package_id(self) -> str:
        return self.name.removesuffix(".xml")


class BulkClient:
    """Lists and downloads bulk data (BILLS or BILLSTATUS) for one Congress.

    BILLS is organized congress/session/type; BILLSTATUS is congress/type.
    """

    def __init__(self, congress: int, http: HttpClient | None = None, collection: str = "BILLS") -> None:
        self.congress = congress
        self.http = http or HttpClient()
        self.collection = collection

    def _list(self, path: str) -> list[dict]:
        resp = self.http.get(f"{BULK_ROOT}/json/{self.collection}/{path}", headers={"Accept": "application/json"})
        return resp.json()["files"]

    def type_folder(self, bill_type: str) -> tuple[list[RemoteFile], str | None]:
        """(XML files, zip URL or None) for a congress/type folder (collections without sessions)."""
        files, zip_url = [], None
        for f in self._list(f"{self.congress}/{bill_type}"):
            if f["name"].endswith(".xml"):
                files.append(RemoteFile(f["name"], f["link"], int(f["size"]), None, bill_type))
            elif f["name"].endswith(".zip"):
                zip_url = f["link"]
        return files, zip_url

    def sessions(self) -> list[int]:
        return sorted(int(f["name"]) for f in self._list(str(self.congress)) if f["folder"])

    def folder(self, session: int, bill_type: str) -> tuple[list[RemoteFile], str | None]:
        """Return (XML files, zip URL or None) for one session/type folder."""
        files, zip_url = [], None
        for f in self._list(f"{self.congress}/{session}/{bill_type}"):
            if f["name"].endswith(".xml"):
                files.append(RemoteFile(f["name"], f["link"], int(f["size"]), session, bill_type))
            elif f["name"].endswith(".zip"):
                zip_url = f["link"]
        return files, zip_url

    def download_file(self, f: RemoteFile) -> bytes:
        return self.http.get(f.url).content

    def download_zip(self, url: str) -> zipfile.ZipFile:
        # Largest zip is ~46 MB, so holding one in memory is fine.
        return zipfile.ZipFile(io.BytesIO(self.http.get(url).content))


class RawStore:
    """Immutable on-disk store for bill XML plus a JSONL manifest of what was downloaded.

    Files are never overwritten. Each manifest line records the package ID, relative
    path, sha256, size, source URL, retrieval time, and how the file arrived.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest_path = root / "manifest.jsonl"
        self.records: dict[str, dict] = {}
        if self.manifest_path.exists():
            with self.manifest_path.open(encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        rec = json.loads(line)
                        self.records[rec["package_id"]] = rec

    def path_for(self, f: RemoteFile) -> Path:
        if f.session is None:
            return self.root / f.bill_type / f.name
        return self.root / str(f.session) / f.bill_type / f.name

    def has(self, f: RemoteFile) -> bool:
        return f.package_id in self.records and self.path_for(f).exists()

    def save(self, f: RemoteFile, data: bytes, via: str, retrieved_at: str | None = None) -> dict:
        """Write `data` for `f` if it isn't on disk yet, and record it in the manifest."""
        path = self.path_for(f)
        if path.exists():
            # On disk but missing from the manifest (e.g. an interrupted run): record what's there.
            data, via = path.read_bytes(), "recovered"
            retrieved_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        rec = {
            "package_id": f.package_id,
            "path": path.relative_to(self.root).as_posix(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "source": "govinfo-bulkdata",
            "source_url": f.url,
            "retrieved_at": retrieved_at or utc_now(),
            "via": via,
        }
        with self.manifest_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec) + "\n")
        self.records[f.package_id] = rec
        return rec

    def iter_records(self) -> Iterator[dict]:
        yield from self.records.values()
