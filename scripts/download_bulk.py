"""Download all 119th Congress bill XML from GovInfo bulk data into data/raw/bills/.

Files already on disk are skipped and never overwritten. Every file is recorded
in data/raw/bills/manifest.jsonl with its sha256 hash and retrieval time.

Two download modes:
- Full runs download each folder's zip (16 requests in all) and extract only the
  files not yet on disk. Downloading ~23,000 files one by one with a polite delay
  would take hours.
- With --limit (test runs) files are downloaded one at a time.

Usage:
    python scripts/download_bulk.py --limit 20      # test run: 20 single files
    python scripts/download_bulk.py                 # everything, via zips
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from navigator.sources.bulk import BILL_TYPES, BulkClient, RawStore, utc_now  # noqa: E402
from navigator.sources.http import HttpClient  # noqa: E402

CONGRESS = 119


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="download at most N new files, one at a time")
    parser.add_argument("--session", type=int, choices=[1, 2], help="only this session")
    parser.add_argument("--type", dest="bill_type", choices=BILL_TYPES, help="only this bill type")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1)")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "raw" / "bills")
    args = parser.parse_args()

    client = BulkClient(CONGRESS, HttpClient(delay=args.delay))
    store = RawStore(args.out)
    sessions = [args.session] if args.session else client.sessions()
    types = [args.bill_type] if args.bill_type else BILL_TYPES

    listed = new = 0
    size_mismatch: list[str] = []
    for session in sessions:
        for bt in types:
            if args.limit is not None and new >= args.limit:
                break
            files, zip_url = client.folder(session, bt)
            listed += len(files)
            missing = [f for f in files if not store.has(f)]
            # Raw files are immutable; a size change upstream is reported, not applied.
            size_mismatch += [
                f.name for f in files
                if store.has(f) and store.records[f.package_id]["size"] != f.size
            ]
            print(f"  {session}/{bt:<8} {len(files):>6} listed, {len(missing):>6} new", flush=True)
            if not missing:
                continue

            if args.limit is not None:
                for f in missing[: args.limit - new]:
                    store.save(f, client.download_file(f), via="file")
                    new += 1
            else:
                if not zip_url:
                    raise SystemExit(f"No zip listed for {session}/{bt}; rerun with --limit to fetch single files.")
                zf = client.download_zip(zip_url)
                retrieved_at = utc_now()
                members = set(zf.namelist())
                for f in missing:
                    if f.name not in members:
                        print(f"    not in zip, fetching singly: {f.name}")
                        store.save(f, client.download_file(f), via="file")
                    else:
                        store.save(f, zf.read(f.name), via=f"zip:{zip_url.rsplit('/', 1)[1]}", retrieved_at=retrieved_at)
                    new += 1

    print(f"\nListed {listed} files; downloaded {new} new; {len(store.records)} in manifest.")
    if size_mismatch:
        print(f"{len(size_mismatch)} files changed size upstream (kept local copy): {size_mismatch[:10]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
