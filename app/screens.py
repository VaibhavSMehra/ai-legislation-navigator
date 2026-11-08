"""Data for the multi-screen UI (app/web/navigator.html): the bill list and the bill view.

The screens follow the UI Mockup Handoff V3 layout (What's Changed, Ask, Bills, Bill view,
Compare, Review queue, Data), but read the app's own graph, so nothing here is sample data:
  bills_index  one row per bill (status, topic codes, flagged readings), built once per graph
  bill_view    service.bill_detail plus status, pitch, code titles, and per provision its TORF
               zone and flagged readings (local only: hosted builds have no TORF, so no zones)
"""

from __future__ import annotations

from navigator.slice import answer as A
from navigator.slice import review
from navigator.slice import status as ST
from navigator.slice.ontology import NAV
from navigator.torf import overlay as torf

from app import service

STATUS = {"law": "Law", "pending": "Pending", "vetoed": "Vetoed", "failed": "Failed"}
# The provision's zone, as a short key the page styles (sg = strongly generative ... sr = strongly restrictive).
ZONE_KEYS = {"Strongly generative": "sg", "Mildly generative": "mg", "Neutral": "n",
             "Mildly restrictive": "mr", "Strongly restrictive": "sr"}


def bill_of(provision_id: str) -> str:
    """'us-ca/2025-2026/sb/53/sec-2' -> 'us-ca/2025-2026/sb/53' (a TORF set id '...#torf/s0' too)."""
    return "/".join(provision_id.split("#", 1)[0].split("/")[:4])


def jurisdiction_label(state: service.AppState, code: str) -> str:
    return state.config["jurisdictions"].get(code, {}).get("label", code)


def _open_sets(state: service.AppState) -> dict[str, list[dict]]:
    """Provision id -> its open flagged readings: hand-written competing readings (review.pending)
    and surfaced TORF interpretation sets nobody has decided. The same items as the review queue
    (service.review_items), read straight from the results instead of building every queue card."""
    g, out = state.graph, {}
    for it in review.pending(g):
        if it["readings"]:
            out.setdefault(it["provision"], []).append(
                {"review_id": it["provision"], "label": "; ".join(it["reasons"][:1]) or "Competing readings",
                 "readings": [{"id": r.get("label") or r.get("id"), "text": r.get("text", "")} for r in it["readings"]]})
    if state.torf:
        done = review.decided_items(g)
        for pid, r in state.torf["provisions"].items():
            for st in r["sets"]:
                if st["surfaced"] and (pid, f"torf/s{st['sentence']}") not in done:
                    out.setdefault(pid, []).append({"review_id": f"{pid}#torf/s{st['sentence']}", "set": st})
    return out


def bills_index(state: service.AppState) -> dict:
    """{bills: [...], codes: {code: title}, jurisdictions: [...], statuses: [...]}, cached on the state
    (a new graph is a new state, so the cache never goes stale)."""
    cached = getattr(state, "_bills_index", None)
    if cached is not None:
        return cached
    g = state.graph
    codes_by_bill: dict[str, set] = {}
    sections: dict[str, int] = {}
    for p in g.subjects(NAV.sectionLabel, None):
        pid = str(g.value(p, NAV.nodeId) or "")
        if not pid:
            continue
        b = bill_of(pid)
        sections[b] = sections.get(b, 0) + 1
        for a in g.objects(p, NAV.assignment):
            if str(g.value(a, NAV.status)) != "rejected" and (t := g.value(a, NAV.topic)) is not None:
                codes_by_bill.setdefault(b, set()).add(str(t).rsplit("/", 1)[1])
    flagged: dict[str, int] = {}
    for pid, sets in _open_sets(state).items():
        flagged[bill_of(pid)] = flagged.get(bill_of(pid), 0) + len(sets)
    pitches = state.pitches or {}
    rows = []
    for b in state.bills:
        st = ST.bill_status(b.get("latest") or "")
        rows.append({"id": b["id"], "name": b["bill"], "title": b["title"], "jurisdiction": b["jurisdiction"],
                     "jurisdiction_label": jurisdiction_label(state, b["jurisdiction"]), "session": b["session"],
                     "status": STATUS[st], "latest_action": b.get("latest") or "", "latest_date": b.get("latestDate") or "",
                     "codes": sorted(codes_by_bill.get(b["id"], ())), "sections": sections.get(b["id"], 0),
                     "flagged": flagged.get(b["id"], 0), "pitch": (pitches.get(b["id"]) or {}).get("pitch", "")})
    rows.sort(key=lambda r: (r["jurisdiction_label"] != "U.S. federal", r["jurisdiction_label"], service._natural(r["name"])))
    out = {"bills": rows, "codes": A.code_titles(g),
           "jurisdictions": sorted({(r["jurisdiction"], r["jurisdiction_label"]) for r in rows}, key=lambda j: j[1]),
           "statuses": [v for v in STATUS.values() if any(r["status"] == v for r in rows)],
           "tonal": state.torf is not None}
    out["jurisdictions"] = [{"code": c, "label": lbl} for c, lbl in out["jurisdictions"]]
    state._bills_index = out
    return out


def bill_view(state: service.AppState, bill_id: str) -> dict | None:
    """One bill for the Bill view screen, or None when it isn't loaded."""
    d = service.bill_detail(state, bill_id)
    if d is None:
        return None
    row = next((r for r in bills_index(state)["bills"] if r["id"] == bill_id), {})
    titles = A.code_titles(state.graph)
    open_sets = _open_sets(state)
    provs = []
    for p in d["provisions"]:
        v = torf.view(state.torf, p["id"], p["text"]) if state.torf else None
        zone = (v or {}).get("headline", {}).get("zone")
        flags = []
        for f in open_sets.get(p["id"], []):
            if "set" not in f:
                flags.append(f)
                continue
            s = next((x for x in (v or {}).get("sets", []) if x["id"] == f["review_id"]), None)
            if s:
                flags.append({"review_id": s["id"], "label": f"Unclear: {s['about']}" if s.get("about") else "Unclear wording",
                              "sentence": s["text"],
                              "readings": [{"id": r["label"], "text": r["text"], "zone": r["zone"]} for r in s["readings"]]})
        provs.append({**p, "zone": zone, "zone_key": ZONE_KEYS.get(zone or "", ""),
                      "ti": (v or {}).get("headline", {}).get("ti"),
                      "sentences": [{"zone": s["zone"], "zone_key": ZONE_KEYS.get(s["zone"], ""), "chars": s["chars"]}
                                    for s in (v or {}).get("sentences", [])],
                      "flags": flags,
                      "topics": [{**t, "title": titles.get(t["code"], "")} for t in p["topics"]]})
    return {**d, "name": d["bill"], "jurisdiction_label": jurisdiction_label(state, d["jurisdiction"]),
            "status": row.get("status") or STATUS[ST.bill_status(d.get("latest_action") or "")],
            "pitch": row.get("pitch", ""), "codes": row.get("codes", []),
            "code_titles": {c: titles.get(c, "") for c in row.get("codes", [])},
            "tonal": state.torf is not None, "provisions": provs}
