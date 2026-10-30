"""Bill profiles: what a bill card shows and what a bill summary says.

profile(g, bill_id) gathers the bill's facts (title, chamber, sponsor, committee, dates, status
stage), its AI provisions with topic codes and legal-effect cues, and the plain-language summary
drafted by the local model (nav:BillSummary), if one was built.

blurb(profile) turns that into sentences, each with the provisions it cites: the model summary
when present (marked "model"), then a sentence of facts written from the record ("record").
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date

from rdflib import RDFS

from navigator.slice import landscape as LS
from navigator.slice.ontology import NAV, iri

FORCE_WORDS = {"restrictive": "prohibits or restricts", "obligative": "requires", "generative": "creates rights or powers",
               "constraintive": "sets conditions", "extinctive": "ends or repeals", "amendatory": "amends existing law",
               "clarificative": "defines terms", "non_binding": "states non-binding policy"}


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
                           "topics": [{"code": c, "pending": st != "accepted"} for c, st in codes], "effects": fs})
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
        "sponsors": [sponsor_name(str(g.value(p, RDFS.label))) for p in g.objects(b, NAV.sponsoredBy)],
        "committees": sorted(str(g.value(c, RDFS.label)) for c in g.objects(b, NAV.referredTo)),
        "companions": sorted(str(g.value(c, RDFS.label)) for c in g.objects(b, NAV.companionOf)),
        "headline_topics": headline, "topics": [c for c, _ in topics.most_common()],
        "effects": [f for f, _ in forces.most_common()], "provisions": provisions, "summary": summary,
        "official_url": str(g.value(b, NAV.officialUrl) or "") or None,
    }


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
                  "Enacted": "It has become law"}[p["stage"]]
        n = len(p["provisions"])
        # Short titles read as names ("the Intelligent Arbitration Act"); long ones are purposes ("To ...").
        name = (f"a bill {p['title'][0].lower()}{p['title'][1:].rstrip('.')}," if p["title"].startswith("To ")
                else f"the {p['title']},")
        sections = "one of its sections deals" if n == 1 else f"{n} of its sections deal"
        out.append({"text": f"{p['bill']}, {name} was introduced{where}{when}{who}. {status}; {sections} with AI.",
                    "cites": [first], "method": "record"})
    return out
