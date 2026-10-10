"""Build tests/fixtures/known_ai_bills.json: a reference set for checking recall.

Lists every House and Senate bill (H.R., S.) in the 119th Congress from Congress.gov,
keeps those whose title contains "artificial intelligence", and samples 9 of them
with a fixed seed. Sampling, not hand-picking, keeps the set independent of what our
GovInfo search happened to find. The NO FAKES Act is added as the 10th bill because
its title doesn't mention AI, so it tests whether we find bills beyond title matches.

The raw bill listing is cached in data/raw/congress/ (pass --refresh to refetch).

Usage:
    python scripts/build_known_bills.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from navigator.sources.congress import CongressClient, load_api_key  # noqa: E402

CONGRESS = 119
BILL_TYPES = ["hr", "s"]
SEED = 119
SAMPLE_SIZE = 9
CACHE = ROOT / "data" / "raw" / "congress" / f"bill_list_{CONGRESS}.json"
OUT = ROOT / "tests" / "fixtures" / "known_ai_bills.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def fetch_bill_list(refresh: bool) -> list[dict]:
    """Return all H.R./S. bills for the Congress, from cache unless `refresh`."""
    if CACHE.exists() and not refresh:
        return json.loads(CACHE.read_text(encoding="utf-8"))["bills"]
    client = CongressClient(load_api_key())
    bills = []
    for bt in BILL_TYPES:
        before = len(bills)
        bills.extend(client.list_bills(CONGRESS, bt))
        print(f"  {bt}: {len(bills) - before} bills", flush=True)
    body = json.dumps(bills, ensure_ascii=False, sort_keys=True)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(
        json.dumps(
            {
                "source": "congress.gov",
                "source_url": f"https://api.congress.gov/v3/bill/{CONGRESS}/{{{','.join(BILL_TYPES)}}}",
                "retrieved_at": utc_now(),
                "content_hash": "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest(),
                "bills": bills,
            },
            indent=1,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return bills


def to_record(bill: dict, reason: str) -> dict:
    bt = bill["type"].lower()
    segment = {"hr": "house-bill", "s": "senate-bill"}[bt]
    return {
        "congress": bill["congress"],
        "bill_type": bt,
        "number": int(bill["number"]),
        "title": bill["title"],
        "congress_gov_url": f"https://www.congress.gov/bill/{bill['congress']}th-congress/{segment}/{bill['number']}",
        "reason": reason,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--refresh", action="store_true", help="refetch the bill list from Congress.gov")
    args = parser.parse_args()

    bills = fetch_bill_list(args.refresh)
    key = lambda b: (BILL_TYPES.index(b["type"].lower()), int(b["number"]))  # noqa: E731

    ai_titled = sorted((b for b in bills if "artificial intelligence" in b["title"].lower()), key=key)
    no_fakes = sorted((b for b in bills if "no fakes" in b["title"].lower()), key=key)
    print(f"{len(bills)} bills listed; {len(ai_titled)} with 'artificial intelligence' in the title; "
          f"NO FAKES matches: {[(b['type'], b['number'], b['title']) for b in no_fakes]}")
    if not no_fakes:
        raise SystemExit("NO FAKES Act not found by title; check the listing.")

    sample = random.Random(SEED).sample(ai_titled, SAMPLE_SIZE)
    records = [to_record(b, "title contains 'artificial intelligence' (seeded sample)") for b in sorted(sample, key=key)]
    records.append(to_record(no_fakes[0], "NO FAKES Act: AI bill whose title doesn't mention AI"))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "description": "Bills known to be about AI, used to measure recall of the GovInfo candidate search.",
                "selection": f"Seeded random sample (seed={SEED}) of {SAMPLE_SIZE} H.R./S. bills whose Congress.gov "
                f"title contains 'artificial intelligence', plus the NO FAKES Act.",
                "source": "congress.gov",
                "built_at": utc_now(),
                "pool_size": len(ai_titled),
                "bills": records,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Wrote {len(records)} bills to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
