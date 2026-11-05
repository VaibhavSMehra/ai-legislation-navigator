"""How an answer is laid out in the UI (no Chainlit here, so it can be tested on its own).

  lede    the opening paragraph, every sentence cited: the narrative for landscape, bill,
          comparison and trend answers; for a lookup, a short overview of the bills found
          (the per-section detail lives in the cards).
  cards   one per cited bill, in the order the answer brings them up: a one-line pitch (drafted
          offline by the local model, citing the sections it rests on; navigator/slice/pitch.py),
          what the bill does (the plain-language summary drafted offline, marked as such), its record
          (sponsor, chamber, status), topics, and a row per cited section that expands into the
          exact section text and the official link. The first few are featured; the rest are
          listed compactly under "More bills". In conversational mode every card leads with its
          pitch and folds the rest into "Details" (the first card opens).
  numbers every cited section gets one number; [n] markers in the lede and the cards open row n.
  compare the side-by-side table of a place comparison (one column per place), each cell's
          cites numbered like the cards' rows.
  findings what the loaded text doesn't contain or can't say (computed, uncited by nature: "None
          of the loaded bills mentions patentability"), shown before the lede.
"""

from __future__ import annotations

from app import service
from app.synthesis import force_label
from navigator.slice import answer as A
from navigator.slice import bills as B
from navigator.slice import labels as L
from navigator.slice import landscape as LS
from navigator.slice.ontology import NAV, iri

FEATURED = 5
STAGE_TONE = {"Introduced": "early", "Reported by committee": "moving", "Passed one chamber": "moving",
              "Passed both chambers": "advanced", "Enacted": "law", "Vetoed": "stopped", "Failed": "stopped"}


def _bill_of(pid: str, bill_ids) -> str | None:
    return next((b for b in bill_ids if pid == b or pid.startswith(b + "/")), None)


def lede(r: dict, profiles: dict[str, dict], order: list[str]) -> list[dict]:
    """The opening paragraph as [{text, cites}]."""
    sentences = [s for s in r["sentences"] if not s["text"].startswith("Also matched")]
    model = r.get("narration") == "provider" and (r.get("provider") == "ollama" or r.get("chat_mode") == "conversational")
    if r["type"] != "lookup" or model:  # the model's answer replaces the overview built here
        return [{"text": s["text"], "cites": s["cites"]} for s in sentences]
    if not order:
        return [{"text": s["text"], "cites": s["cites"]} for s in sentences]
    subject = r["route"].get("subject_shown") or r["route"].get("subject") or "this subject"
    if r.get("findings"):  # the findings already said nothing matches exactly: these are related, not "on" it
        subject = f"related subjects ({subject})" if len(subject) < 60 else "related subjects"
    first = {b: next((c for c in r["citations"] if _bill_of(c, [b])), None) for b in order}
    n_prov = len([c for c in r["citations"] if _bill_of(c, order)])
    out = [{"text": f"{_n(len(order), 'loaded bill has', 'loaded bills have')} {_n(n_prov, 'section', 'sections')} "
                    f"on {subject}.", "cites": [first[b] for b in order[:3] if first[b]]}]
    if len(order) > 1:
        early = [b for b in order if profiles[b]["stage"] == "Introduced"]
        law = [b for b in order if profiles[b]["stage"] == "Enacted"]
        if len(early) == len(order):
            text = "All of them are still in committee."
        else:
            text = f"{len(early)} of them are still in committee" + (
                f"; {_join([profiles[b]['bill'] for b in law])} {'has' if len(law) == 1 else 'have'} become law."
                if law else "; the rest have moved further.")
        cites = [first[b] for b in (law + early)[:3] if first[b]]
        if law:  # it names the enacted bills, so it cites each of them
            cites = list(dict.fromkeys([first[b] for b in law if first[b]] + cites))
        out.append({"text": text, "cites": cites})
    lead = profiles[order[0]]
    if first[order[0]]:
        out.append({"text": f"The closest match is {lead['bill']}, " + (
            f"a bill {lead['title'][0].lower()}{lead['title'][1:].rstrip('.')}." if lead["title"].startswith("To ")
            else f"the {lead['title']}."), "cites": [first[order[0]]]})
    return out


def build(state, r: dict, seconds: float) -> dict:
    """Everything the Findings card needs, plus the numbered lede."""
    bill_ids = [b["id"] for b in state.bills]
    cited = list(r["citations"])
    order: list[str] = []

    def add_bill(pid):
        b = _bill_of(pid, bill_ids)
        if b and b not in order:
            order.append(b)

    if r["type"] == "landscape" and r.get("landscape"):
        for t in r["landscape"]["top_bills"]:
            if t["id"] not in order:
                order.append(t["id"])
    for s in r["sentences"]:
        for c in s["cites"]:
            add_bill(c)
    for c in cited:
        add_bill(c)
    profiles = {b: B.profile(state.graph, b) for b in order}
    profiles = {b: p for b, p in profiles.items() if p}
    order = [b for b in order if b in profiles]

    para = lede(r, profiles, order)
    numbers: dict[str, int] = {}

    def num(pid):
        if pid not in numbers:
            numbers[pid] = len(numbers) + 1
        return numbers[pid]

    for s in para:
        s["marks"] = [num(c) for c in dict.fromkeys(s["cites"])]

    cards = []
    for k, b in enumerate(order):
        p = profiles[b]
        blurb = B.blurb(p)
        rows_ids = [c for c in cited if _bill_of(c, [b])]
        if r["type"] == "bill":
            rows_ids = [x["id"] for x in p["provisions"]]
        for s in blurb:
            rows_ids += [c for c in s["cites"] if c not in rows_ids]
        pitch = _pitch(state, p)
        if pitch:
            rows_ids += [c for c in pitch["cites"] if c not in rows_ids]
        for s in blurb + ([pitch] if pitch else []):
            s["marks"] = [num(c) for c in dict.fromkeys(s["cites"])]
        rows = [_row(state, r, p, pid, num(pid)) for pid in _section_order(p, rows_ids)]
        cards.append({
            "id": b, "bill": p["bill"], "title": p["title"], "featured": k < FEATURED,
            "tagline": (p["summary"] or {}).get("tagline", ""), "pitch": pitch,
            "summary": [s for s in blurb if s["method"] == "model"],
            "record": next((s for s in blurb if s["method"] == "record"), None),
            "model": (p["summary"] or {}).get("model", ""),
            "stage": p["stage"], "tone": STAGE_TONE.get(p["stage"], "early"), "chamber": p["chamber"],
            "introduced": B.nice_date(p["introduced"]) if p["introduced"] else "",
            "sponsor": p["sponsors"][0] if p["sponsors"] else "", "committee": p["committees"][0] if p["committees"] else "",
            "topics": [{"code": c, "label": L.label(c)} for c in p["topics"][:4]],
            "official_url": p["official_url"], "rows": rows, "sections": len(p["provisions"]),
            "companions": p["companions"],
            "effect": _effect_counts(p),
            "versions": [{"name": v["name"], "date": B.nice_date(v["date"])} for v in p.get("versions", [])],
        })
    compare = None
    if r.get("places"):
        compare = {"subject": r["places"]["subject"], "columns": r["places"]["columns"],
                   "rows": [{"label": row["label"], "cells": [_cell(c, num) for c in row["cells"]]}
                            for row in r["places"]["rows"]]}
    route = r["route"]
    return {
        "lede": para, "cards": cards, "numbers": numbers, "findings": r.get("findings", []), "compare": compare,
        "topics": [{"code": c, "label": L.label(c)} for c in (route.get("codes") or [])][:3],
        "notes": [n for n in r["notes"] if not n.startswith("No jurisdiction named")],
        "meta": {"seconds": round(seconds, 1), "bills": len(cards), "sections": len(numbers),
                 "narration": r.get("narration"), "type": r["type"], "chat_mode": r.get("chat_mode", "rules")},
    }


def _effect_counts(p: dict) -> dict[str, int]:
    """The bill's AI sections by legal effect: {restrictive, enabling, both} (zeros left out)."""
    counts = {k: 0 for k in LS.SPLIT}
    for x in p["provisions"]:
        if k := LS.split_of(x["effects"]):
            counts[k] += 1
    return {k: v for k, v in counts.items() if v}


def _cell(c: dict, num) -> dict:
    """A side-by-side cell with its cites numbered; a cell listing every bill keeps one item each."""
    out = {"text": c["text"], "marks": [num(x) for x in c["cites"]]}
    if c.get("items"):
        out["items"] = [{"text": i["text"], "marks": [num(x) for x in i["cites"]]} for i in c["items"]]
    return out


def _pitch(state, p: dict) -> dict | None:
    """{text, cites, model} for the bill's pitch, citing only sections the graph still has."""
    rec = (getattr(state, "pitches", None) or {}).get(p["id"])
    have = {x["id"] for x in p["provisions"]}
    cites = [c for c in (rec or {}).get("provisions", []) if c in have]
    if not rec or not cites:
        return None
    return {"text": rec["pitch"], "cites": cites, "model": rec.get("model", "")}


def _section_order(p: dict, ids: list[str]) -> list[str]:
    rank = {x["id"]: k for k, x in enumerate(p["provisions"])}
    return sorted(dict.fromkeys(ids), key=lambda i: rank.get(i, 10_000))


def _row(state, r: dict, p: dict, pid: str, n: int) -> dict:
    """One cited section: what matched, and the source to expand."""
    prov = next((x for x in p["provisions"] if x["id"] == pid), {"section": "", "heading": "", "topics": [], "effects": []})
    c = r["citations"].get(pid) or service.citation(state, pid, A._prov_meta(state, pid))
    g = state.graph
    text = str(g.value(iri(pid), NAV.text) or "")
    quote = c.get("quote") or text[:300]
    return {
        "n": n, "id": pid, "section": prov["section"], "heading": prov["heading"],
        "chip": c.get("chip") or f"{p['bill']} · {prov['section']}",
        "why": _why(r, pid), "effects": [force_label(f) for f in prov["effects"][:3]],
        "topics": [{"code": t["code"], "label": L.label(t["code"]), "pending": t["pending"]} for t in prov["topics"][:3]],
        "context": c.get("context"), "quote": _clip(quote, 600), "text": text[:6000], "truncated": len(text) > 6000,
        "deep_link": c.get("deep_link"), "official_url": c.get("official_url") or p["official_url"],
        "url_status": c.get("url_status"), "status": c.get("status") or p["latest_action"],
        "status_date": c.get("status_date") or p["latest_date"],
        "readings": [{"label": x["label"], "text": x["text"]} for x in r.get("readings", {}).get(pid, [])],
        # "new"/"changed" only mean something against an earlier version; on a bill's first text every section is new.
        "change": prov.get("change", "") if len(p.get("versions") or []) > 1 else "",
        "torf": (r.get("torf") or {}).get(pid) or service.tonal(state, [pid]).get(pid),
    }


def _why(r: dict, pid: str) -> str:
    """Why this section is in the answer, in a few words."""
    for s in r["sentences"]:
        if pid in s["cites"] and r["type"] in ("lookup", "comparison"):
            t = s["text"]
            for marker in (") addresses arbitration and uses ", ") is labeled ", ") mentions ", ") discusses "):
                if marker in t:
                    rest = t.split(marker, 1)[1]
                    return {") addresses arbitration and uses ": "Arbitration wording: ",
                            ") is labeled ": "Labeled ", ") mentions ": "Mentions ",
                            ") discusses ": "Discusses "}[marker] + rest.split(" Legal effect:")[0].rstrip(".")
    return ""


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""
