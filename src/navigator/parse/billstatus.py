"""Parse GovInfo BILLSTATUS XML (format 3.x) into plain dicts.

Extracts what the knowledge graph needs: bill identity and titles, sponsor and
cosponsors, committee referrals, latest action, policy area, related bills (including
CRS "identical bill" flags, used to check companion detection), and text versions.
"""

from __future__ import annotations

from lxml import etree

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)


def _t(el, path: str) -> str:
    return " ".join((el.findtext(path) or "").split())


def _member(item, role: str) -> dict:
    return {
        "bioguide_id": _t(item, "bioguideId"), "name": _t(item, "fullName"),
        "first_name": _t(item, "firstName"), "last_name": _t(item, "lastName"),
        "party": _t(item, "party"), "state": _t(item, "state"), "district": _t(item, "district"),
        "role": role, "date": _t(item, "sponsorshipDate"),
        "original": _t(item, "isOriginalCosponsor") == "True",
        "withdrawn": _t(item, "sponsorshipWithdrawnDate"),
    }


def parse(xml: bytes) -> dict:
    root = etree.fromstring(xml, _PARSER)
    b = root.find("bill")
    committees = []
    for c in b.findall("committees/item"):
        committees.append({
            "system_code": _t(c, "systemCode"), "name": _t(c, "name"), "chamber": _t(c, "chamber"),
            "type": _t(c, "type"),
            "activities": [{"name": _t(a, "name"), "date": _t(a, "date")} for a in c.findall("activities/item")],
            "subcommittees": [{"system_code": _t(s, "systemCode"), "name": _t(s, "name")}
                              for s in c.findall("subcommittees/item")],
        })
    related = []
    for r in b.findall("relatedBills/item"):
        related.append({
            "congress": _t(r, "congress"), "type": _t(r, "type").lower(), "number": _t(r, "number"),
            "title": _t(r, "title"),
            "relationships": [{"type": _t(d, "type"), "identified_by": _t(d, "identifiedBy")}
                              for d in r.findall("relationshipDetails/item")],
        })
    return {
        "congress": _t(b, "congress"), "type": _t(b, "type").lower(), "number": _t(b, "number"),
        "title": _t(b, "title"), "introduced_date": _t(b, "introducedDate"),
        "origin_chamber": _t(b, "originChamber"), "update_date": _t(b, "updateDate"),
        "policy_area": _t(b, "policyArea/name"),
        "sponsors": [_member(i, "sponsor") for i in b.findall("sponsors/item")],
        "cosponsors": [_member(i, "cosponsor") for i in b.findall("cosponsors/item")],
        "committees": committees,
        "latest_action": {"date": _t(b, "latestAction/actionDate"), "text": _t(b, "latestAction/text")},
        "related_bills": related,
        "text_versions": [{"type": _t(v, "type"), "date": _t(v, "date")} for v in b.findall("textVersions/item")],
    }
