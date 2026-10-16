"""Download 119th Congress BILLSTATUS XML from GovInfo bulk data into data/raw/billstatus/.

BILLSTATUS files hold sponsor, cosponsors, committees, actions, related bills, and text
versions for each bill. Same rules as download_bulk.py: files already on disk are skipped
and never overwritten, and every file is recorded in data/raw/billstatus/manifest.jsonl
with its sha256 hash and retrieval time. Full runs use the per-type zips (8 requests);
--limit downloads single files.

Usage:
    python scripts/download_billstatus.py --limit 20     # test run
    python scripts/download_billstatus.py                # everything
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
    parser.add_argument("--type", dest="bill_type", choices=BILL_TYPES, help="only this bill type")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1)")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "raw" / "billstatus")
    args = parser.parse_args()

    client = BulkClient(CONGRESS, HttpClient(delay=args.delay), collection="BILLSTATUS")
    store = RawStore(args.out)
    listed = new = 0
    for bt in [args.bill_type] if args.bill_type else BILL_TYPES:
        if args.limit is not None and new >= args.limit:
            break
        files, zip_url = client.type_folder(bt)
        listed += len(files)
        missing = [f for f in files if not store.has(f)]
        print(f"  {bt:<8} {len(files):>6} listed, {len(missing):>6} new", flush=True)
        if not missing:
            continue
        if args.limit is not None:
            for f in missing[: args.limit - new]:
                store.save(f, client.download_file(f), via="file")
                new += 1
            continue
        if not zip_url:
            raise SystemExit(f"No zip listed for {bt}; rerun with --limit to fetch single files.")
        zf = client.download_zip(zip_url)
        retrieved_at = utc_now()
        members = set(zf.namelist())
        for f in missing:
            if f.name in members:
                store.save(f, zf.read(f.name), via=f"zip:{zip_url.rsplit('/', 1)[1]}", retrieved_at=retrieved_at)
            else:
                print(f"    not in zip, fetching singly: {f.name}")
                store.save(f, client.download_file(f), via="file")
            new += 1

    print(f"\nListed {listed} files; downloaded {new} new; {len(store.records)} in manifest.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
