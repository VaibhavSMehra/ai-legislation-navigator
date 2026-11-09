"""Bill profiles: what a bill card shows and what a bill summary says.

profile(g, bill_id) gathers the bill's facts (title, chamber, sponsor, committee, dates, status
stage), its AI provisions with topic codes and legal-effect cues, and the plain-language summary
drafted by the local model (nav:BillSummary), if one was built.

blurb(profile) turns that into sentences, each with the provisions it cites: the model summary
when present (marked "model"), then a sentence of facts written from the record ("record").
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

from rdflib import RDFS

from navigator.slice import landscape as LS
from navigator.slice.ontology import NAV, iri

FORCE_WORDS = {"restrictive": "prohibits or restricts", "obligative": "requires", "generative": "creates rights or powers",
               "constraintive": "sets conditions", "extinctive": "ends or repeals", "amendatory": "amends existing law",
               "clarificative": "defines terms", "non_binding": "states non-binding policy"}


# Bill records as the pipeline stored them (navigator.pipeline.store); they keep the sponsors in the
# source's order, primary sponsor first. The graph has no order for nav:sponsoredBy.
RECORDS = Path(__file__).resolve().parents[3] / "data" / "pipeline" / "records"


@lru_cache(maxsize=4096)
def _record_sponsors(bill_id: str) -> tuple[str, ...]:
    """The bill's sponsors in the source's order (primary first), from its stored record; () if none."""
    try:
        rec = json.loads((RECORDS / (bill_id.replace("/", "__") + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple(str(x.get("name", "") if isinstance(x, dict) else x) for x in rec.get("sponsors") or [])


def sponsors_in_order(bill_id: str, raw: list[str]) -> list[str]:
    """The graph's sponsor labels, primary sponsor first: in the record's order when the record is
    here, else alphabetically (so the first-named sponsor is at least the same on every run)."""
    order = {name: i for i, name in enumerate(_record_sponsors(bill_id))}
    return sorted(raw, key=lambda n: (order.get(n, len(order)), n))


def sponsor_name(raw: str) -> str:
    """"Rep. Schweikert, David [R-AZ-1]" -> "Rep. David Schweikert (R-AZ)"."""
    m = re.match(r"(\w+\.)\s+([^,]+),\s+([^\[]+?)\s*\[(\w)-(\w\w)(?:-(?:\d+|At Large))?\]", raw)
    if not m:
        return raw
    title, last, first, party, state = m.groups()
    first = first.split()[0]
    return f"{title} {first} {last} ({party}-{state})"


def nice_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def profile(g, bill_id: str) -> dict | None:
    b = iri(bill_id)
    if g.value(b, NAV.nodeId) is None:
        return None
    provisions = []
    topics, forces = Counter(), Counter()
    for p in g.objects(b, NAV.hasProvision):
        codes = sorted({(str(g.value(a, NAV.topic)).rsplit("/", 1)[1], str(g.value(a, NAV.status)))
                        for a in g.objects(p, NAV.assignment)})
        codes = [(c, st) for c, st in codes if st != "rejected"]
        fs = sorted({str(g.value(d, NAV.deonticForce)) for d in g.objects(p, NAV.hasDeonticTag)})
        topics.update(c for c, _ in codes)
        forces.update(fs)
        provisions.append({"id": str(g.value(p, NAV.nodeId)), "section": str(g.value(p, NAV.sectionLabel)),
                           "heading": str(g.value(p, NAV.heading) or ""),
                           "topics": [{"code": c, "pending": st != "accepted"} for c, st in codes], "effects": fs,
                           "change": str(g.value(p, NAV.sectionChange) or "")})
    provisions.sort(key=lambda x: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x["section"])])
    summary = None
    s = g.value(b, NAV.hasSummary)
    if s is not None:
        sents = sorted(g.objects(s, NAV.hasSentence), key=lambda x: int(g.value(x, NAV.order) or 0))
        summary = {"tagline": str(g.value(s, NAV.tagline) or ""), "model": str(g.value(s, NAV.model) or ""),
                   "sentences": [{"text": str(g.value(x, NAV.text)),
                                  "provisions": sorted(str(g.value(p, NAV.nodeId)) for p in g.objects(x, NAV.citesProvision))}
                                 for x in sents]}
    latest = str(g.value(b, NAV.latestAction) or "")
    headline = [str(h).rsplit("/", 1)[1] for h in g.objects(b, NAV.headlineTopic)]
    return {
        "id": bill_id, "bill": str(g.value(b, RDFS.label)), "title": str(g.value(b, NAV.title) or ""),
        "chamber": str(g.value(b, NAV.chamber) or ""), "introduced": str(g.value(b, NAV.introducedDate) or ""),
        "latest_action": latest, "latest_date": str(g.value(b, NAV.latestActionDate) or ""),
        "stage": LS.stage(latest),
        "sponsors": [sponsor_name(n) for n in sponsors_in_order(bill_id, [str(g.value(p, RDFS.label))
                                                                         for p in g.objects(b, NAV.sponsoredBy)])],
        "committees": sorted(str(g.value(c, RDFS.label)) for c in g.objects(b, NAV.referredTo)),
        "companions": sorted(str(g.value(c, RDFS.label)) for c in g.objects(b, NAV.companionOf)),
        "headline_topics": headline, "topics": [c for c, _ in topics.most_common()],
        "effects": [f for f, _ in forces.most_common()], "provisions": provisions, "summary": summary,
        "official_url": str(g.value(b, NAV.officialUrl) or "") or None,
        "versions": versions(g, b),
    }


# GovInfo version codes in words (state sources name versions already: "introduced", "amended").
VERSION_NAMES = {"ih": "introduced in the House", "is": "introduced in the Senate", "rh": "reported in the House",
                 "rs": "reported in the Senate", "rfs": "referred in the Senate", "rfh": "referred in the House",
                 "eh": "passed the House", "es": "passed the Senate", "eas": "Senate amendment", "eah": "House amendment",
                 "pcs": "placed on the Senate calendar", "pch": "placed on the House calendar", "enr": "enrolled",
                 "ats": "agreed to (Senate)", "ath": "agreed to (House)", "cps": "considered and passed (Senate)",
                 "cph": "considered and passed (House)", "rds": "received in the Senate", "rhs": "received in the House"}


def versions(g, b) -> list[dict]:
    """The bill's text versions, oldest first: [{code, name, date}] (only versions with a date)."""
    out = []
    for v in g.objects(b, NAV.hasVersion):
        d = g.value(v, NAV.versionDate)
        if d is None:
            continue
        code = str(g.value(v, NAV.versionCode) or "")
        out.append({"code": code, "name": VERSION_NAMES.get(code, code), "date": str(d)})
    return sorted(out, key=lambda x: x["date"])


def blurb(p: dict) -> list[dict]:
    """Sentences about the bill, each {text, cites, method}: the model summary, then the record."""
    out = []
    first = p["provisions"][0]["id"] if p["provisions"] else None
    if p["summary"]:
        out += [{"text": s["text"], "cites": s["provisions"], "method": "model"} for s in p["summary"]["sentences"]]
    if first:
        who = f" by {p['sponsors'][0]}" if p["sponsors"] else ""
        when = f" on {nice_date(p['introduced'])}" if p["introduced"] else ""
        where = f" in the {p['chamber']}" if p["chamber"] else ""
        status = {"Introduced": f"It is still in committee{' (' + p['committees'][0] + ')' if p['committees'] else ''}",
                  "Reported by committee": "It has been reported by committee",
                  "Passed one chamber": "It has passed one chamber",
                  "Passed both chambers": "It has passed both chambers",
                  "Enacted": "It has become law", "Vetoed": "It was vetoed",
                  "Failed": "It did not pass (it died or failed)"}[p["stage"]]
        n = len(p["provisions"])
        # Short titles read as names ("the Intelligent Arbitration Act"); long ones are purposes ("To ...").
        name = (f"a bill {p['title'][0].lower()}{p['title'][1:].rstrip('.')}," if p["title"].startswith("To ")
                else f"the {p['title'].rstrip('.')},")
        sections = "one of its sections deals" if n == 1 else f"{n} of its sections deal"
        out.append({"text": f"{p['bill']}, {name} was introduced{where}{when}{who}. {status}; {sections} with AI.",
                    "cites": [first], "method": "record"})
    vs = p.get("versions") or []
    if len(vs) > 1 and first:
        changed = [x for x in p["provisions"] if x.get("change") == "changed"]
        steps = ", then ".join(f"{v['name']} ({nice_date(v['date'])})" for v in vs)
        tail = (f"; in the latest, {', '.join(x['section'] for x in changed)} changed" if changed
                else "; its AI sections are unchanged in the latest" if any(x.get("change") for x in p["provisions"]) else "")
        out.append({"text": f"It has {len(vs)} text versions: {steps}{tail}.",
                    "cites": [changed[0]["id"] if changed else first], "method": "record"})
    return out
