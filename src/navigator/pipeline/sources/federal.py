"""Federal source: GovInfo (bill text) and Congress.gov (status), queried for changes only.

changes(since)  - GovInfo BILLS packages modified since `since` (a new or revised text version)
                - Congress.gov bills updated since `since` (actions, sponsors, text)
                Both are narrowed to one Congress and to BILL_TYPES. A bill seen by both listings
                is one change; its change_token joins both listings' timestamps.
fetch(key)      Congress.gov detail, text versions, committees and related bills (4 calls; an
                "Identical bill" relation, identified by CRS, makes a companion), then the latest
                text version's XML from GovInfo (1 call), all in memory through the shared HTTP
                client. Sections come from the same parser the batch pipeline uses
                (parse/provisions + tagging/mentions.group_sections), so section IDs match
                data/bills/*.json.

Nothing is written to disk here: no data/raw/ files.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from navigator.parse import text as bill_text
from navigator.parse.provisions import provisions
from navigator.pipeline.sources.base import Change, Source, sha256
from navigator.pipeline.state import utc_now
from navigator.slice import ids
from navigator.sources import packages as P
from navigator.sources.congress import CongressClient
from navigator.sources.govinfo import GovInfoClient
from navigator.tagging.mentions import group_sections

SCHEMA_VERSION = "bill-json/1"
JURISDICTION = "US-federal"
ID_PREFIX = "us-fed"
BILL_TYPES = ("hr", "s", "hjres", "sjres")  # bills and joint resolutions: the ones that can become law
_VERSION_IN_URL = re.compile(r"BILLS-\d+[a-z]+\d+([a-z][a-z0-9]*)\.\w+$")
FIRST_YEAR = lambda congress: 1789 + 2 * (int(congress) - 1)  # noqa: E731 - the 119th began in 2025


def bill_key(congress: int | str, bill_type: str, number: int | str) -> str:
    return ids.bill_id(ID_PREFIX, congress, bill_type, number)


def parse_key(key: str) -> tuple[int, str, int]:
    prefix, congress, btype, number = key.split("/")
    if prefix != ID_PREFIX:
        raise ValueError(f"not a federal bill key: {key}")
    return int(congress), btype, int(number)


def identical_bills(related: list[dict], bill_types=BILL_TYPES) -> list[str]:
    """Companion bill keys: Congress.gov related bills marked "Identical bill" (identified by CRS)."""
    return sorted({bill_key(r["congress"], str(r["type"]).lower(), r["number"]) for r in related
                   if any(d.get("type") == "Identical bill" for d in r.get("relationshipDetails") or [])
                   and str(r["type"]).lower() in bill_types})


def _iso(ts: str) -> str:
    """'2026-10-28' or '2026-10-28T04:00:00Z' -> the date part, for ordering version history."""
    return ts[:10]


class FederalSource(Source):
    name = "federal"

    def __init__(self, govinfo: GovInfoClient, congress: CongressClient, congress_number: int = 119,
                 bill_types: tuple[str, ...] = BILL_TYPES, now=utc_now) -> None:
        self.govinfo, self.congress = govinfo, congress
        self.congress_number, self.bill_types, self.now = congress_number, bill_types, now

    # What changed ---------------------------------------------------------------------------

    def changes(self, since: str | None) -> list[Change]:
        now = self.now()
        since = since or (datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=1)) \
            .astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tokens: dict[str, set[str]] = {}
        hints: dict[str, str] = {}
        for p in self.govinfo.modified_since("BILLS", since, congress=self.congress_number):
            try:
                congress, btype, number, version = P.parse_package_id(p["packageId"])
            except ValueError:
                continue
            if btype not in self.bill_types or congress != self.congress_number:
                continue
            key = bill_key(congress, btype, number)
            tokens.setdefault(key, set()).add(f"govinfo:{p['packageId']}@{p.get('lastModified', '')}")
            hints[key] = version
        for b in self.congress.updated_bills(self.congress_number, since, now):
            btype = str(b.get("type", "")).lower()
            if btype not in self.bill_types:
                continue
            key = bill_key(b["congress"], btype, b["number"])
            tokens.setdefault(key, set()).add(f"congress:{b.get('updateDateIncludingText') or b.get('updateDate', '')}")
        return [{"bill_key": k, "change_token": ";".join(sorted(t)), "version_hint": hints.get(k)}
                for k, t in sorted(tokens.items())]

    # Fetch ----------------------------------------------------------------------------------

    def versions(self, congress: int, btype: str, number: int) -> list[dict]:
        """Text versions oldest first, each with its GovInfo package (from the format URLs)."""
        out = []
        for tv in self.congress.bill_part(congress, btype, number, "text", "textVersions"):
            code = next((m.group(1) for f in tv.get("formats", []) if (m := _VERSION_IN_URL.search(f.get("url", "")))),
                        None)
            if code is None or not tv.get("date"):
                continue  # a listed version with no published text yet
            pid = P.package_id(congress, btype, number, code)
            out.append({"version": code, "version_id": ids.version_id(bill_key(congress, btype, number), code),
                        "date": _iso(tv["date"]), "type": tv.get("type", ""), "package_id": pid,
                        "source_url": f"https://www.govinfo.gov/app/details/{pid}", "content_hash": None})
        return sorted(out, key=lambda v: v["date"])

    def fetch(self, key: str) -> dict:
        congress, btype, number = parse_key(key)
        bill = self.congress.bill(congress, btype, number)
        versions = self.versions(congress, btype, number)
        if not versions:
            raise LookupError(f"{key}: no text version published yet")
        latest = versions[-1]
        committees = self.congress.bill_part(congress, btype, number, "committees", "committees")
        related = self.congress.bill_part(congress, btype, number, "relatedbills", "relatedBills")
        companion_ids = identical_bills(related, self.bill_types)
        xml = self.govinfo.package_content(latest["package_id"], "xml")
        retrieved = utc_now()
        content_hash = "sha256:" + sha256_bytes(xml)
        latest["content_hash"] = content_hash

        root = bill_text.parse(xml)
        provs = provisions(root)
        sections = group_sections(provs)
        node_ids = ids.section_ids(key, [(k, s.label) for k, s in enumerate(sections)])
        html, pdf, page = P.links(latest["package_id"])
        year = int(latest["date"][:4])  # the session the carried text version was printed in
        sponsors = bill.get("sponsors") or []
        return {
            "schema_version": SCHEMA_VERSION, "id": key, "jurisdiction": JURISDICTION, "session": str(congress),
            "congress_session": 1 if year <= FIRST_YEAR(congress) else 2,
            "chamber": bill.get("originChamber", ""), "bill_type": btype,
            "bill_type_label": P.BILL_TYPES[btype][1], "number": number,
            "version": latest["version"], "version_id": latest["version_id"],
            "bill": f"{P.BILL_TYPES[btype][0]} {number}", "title": bill.get("title", ""),
            "package_id": latest["package_id"], "introduced_date": bill.get("introducedDate", ""),
            "origin_chamber": bill.get("originChamber", ""), "policy_area": (bill.get("policyArea") or {}).get("name", ""),
            "latest_action": {"date": (bill.get("latestAction") or {}).get("actionDate", ""),
                              "text": (bill.get("latestAction") or {}).get("text", "")},
            "sponsors": [s.get("fullName", "") for s in sponsors],
            "cosponsor_count": int((bill.get("cosponsors") or {}).get("count", 0) or 0),
            "committees": [c.get("name", "") for c in committees],
            "companions": [],  # batch records name companions by label; pipeline records by ID:
            "companion_ids": companion_ids,
            "urls": {"govinfo_html": html, "govinfo_pdf": pdf, "congress_gov": bill.get("legislationUrl") or page,
                     "billstatus": f"https://www.govinfo.gov/bulkdata/BILLSTATUS/{congress}/{btype}/BILLSTATUS-{congress}{btype}{number}.xml"},
            "source": {"name": "govinfo+congress.gov", "bill_text": f"https://api.govinfo.gov/packages/{latest['package_id']}/xml",
                       "status": f"https://api.congress.gov/v3/bill/{congress}/{btype}/{number}",
                       "retrieved_at": retrieved, "content_hash": content_hash},
            "versions": [{k: v[k] for k in ("version", "version_id", "date", "source_url", "content_hash", "package_id", "type")}
                         for v in versions],
            "sections": [{"id": node_ids[k], "source_ref": f"{latest['package_id']}#{k}", "label": s.label,
                          "heading": s.heading, "section_index": k, "chars": len(s.text),
                          "text": s.text, "text_sha256": sha256(s.text)} for k, s in enumerate(sections)],
            # The parsed provisions (subsections), so screening sees what the batch unit rules see.
            # In memory only: the pipeline drops them before saving the processed record.
            "provisions": [asdict(p) for p in provs],
        }


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
