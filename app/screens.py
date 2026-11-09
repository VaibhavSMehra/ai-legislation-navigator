"""Data for the multi-screen UI (app/web/navigator.html): the bill list and the bill view.

The screens follow the UI Mockup Handoff V3 layout (What's Changed, Ask, Bills, Bill view,
Compare, Review queue, Data), but read the app's own graph, so nothing here is sample data:
  bills_index  one row per bill (status, topic codes, flagged readings), built once per graph
  compare      the Compare screen: cited rows per bill, computed findings, optional write-up
  review_cases / review_case / decisions   the Review queue: open cases, one case's card, the log
  changes      What's Changed: movement in a period, with "why it matters" and a rank per reader
  data_status  the Data screen: what's loaded, graph version, pipeline runs, API use, sources
  bill_view    service.bill_detail plus status, pitch, code titles, and per provision its TORF
               zone and flagged readings (local only: hosted builds have no TORF, so no zones)
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from navigator.slice import answer as A
from navigator.slice import review
from navigator.slice import status as ST
from navigator.slice.ontology import NAV
from navigator.torf import overlay as torf

from app import service
from app.synthesis import force_label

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
        loaded = {b["id"] for b in state.bills}
        for pid, r in state.torf["provisions"].items():
            if bill_of(pid) not in loaded:  # TORF results can outlive a bill the graph no longer has
                continue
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


MAX_COMPARE = 6


def compare(state: service.AppState, ids: list[str], narrate: bool = False) -> dict:
    """The Compare screen: one column per bill (up to MAX_COMPARE), rows computed from the graph and
    each cited to the provision it came from, and findings computed from those rows (shared and
    differing codes, status, jurisdiction, flagged readings). `narrate` also returns the cited
    write-up (service.summarize: the model writes it from the same facts, the verifier checks it)."""
    index = {r["id"]: r for r in bills_index(state)["bills"]}
    ids = [i for i in dict.fromkeys(ids) if i in index][:MAX_COMPARE]
    titles = A.code_titles(state.graph)
    out = {"ids": ids, "columns": [], "findings": [], "citations": {}, "sentences": [], "tonal": state.torf is not None}
    if not ids:
        return out
    ans = A.Answer("compare", {"type": "summary"})
    A._comparison(ans, state, ids, [])
    grid = {g["bill_id"]: g["cells"] for g in ans.grid}
    cites = {**ans.cell_citations, **ans.citations}
    zones_by_bill: dict[str, dict] = {}
    if state.torf:
        for pid, r in state.torf["provisions"].items():
            b = bill_of(pid)
            if b in index and (z := (r.get("headline") or {}).get("zone")):
                zones_by_bill.setdefault(b, {}).setdefault(z, 0)
                zones_by_bill[b][z] += 1
    for bid in ids:
        row, cells = index[bid], grid.get(bid, {})
        head = (cells.get("final_topic") or [{}])[0]
        out["columns"].append({
            "id": bid, "name": row["name"], "title": row["title"], "jurisdiction": row["jurisdiction_label"],
            "session": row["session"], "status": row["status"], "latest_action": row["latest_action"],
            "latest_date": row["latest_date"], "pitch": row["pitch"], "sections": row["sections"], "flagged": row["flagged"],
            "headline": {"code": head.get("value") if head.get("value") != "none" else "", "cite": head.get("cite"),
                         "title": titles.get(head.get("value", ""), "")},
            "codes": [{"code": c["value"], "title": titles.get(c["value"], ""), "cite": c["cite"]} for c in cells.get("topics", [])],
            "legal_effect": [{"label": force_label(c["force"]), "count": c["count"], "cite": c["cite"]}
                             for c in cells.get("legal_effect", [])],
            "actors": [{"label": c["value"], "cite": c["cite"]} for c in cells.get("actors", [])],
            "zones": [{"zone": z, "zone_key": ZONE_KEYS[z], "count": zones_by_bill.get(bid, {}).get(z, 0)}
                      for z in ZONE_KEYS if zones_by_bill.get(bid, {}).get(z)],
        })
    out["citations"] = {pid: service.citation(state, pid, v) for pid, v in cites.items()}
    out["findings"] = _findings(out["columns"], titles)
    if narrate and len(ids) >= 2:
        r = service.summarize(state, bill_ids=ids)
        out["sentences"], out["narration"] = r["sentences"], r["narration"]
        out["citations"].update(r["citations"])
    return out


def _findings(cols: list[dict], titles: dict[str, str]) -> list[dict]:
    """Converge / diverge / for review, computed from the columns, never a judgment about intent."""
    if len(cols) < 2:
        return []
    out = []
    names = [c["name"] for c in cols]
    both = "Both" if len(cols) == 2 else f"All {len(cols)}"
    code_sets = [{k["code"] for k in c["codes"]} for c in cols]
    shared = sorted(set.intersection(*code_sets)) if all(code_sets) else []
    if shared:
        listed = "; ".join(f"{c} ({titles[c]})" if titles.get(c) else c for c in shared[:4])
        out.append({"kind": "converge", "text": f"{both} carry {listed}" + (f" and {len(shared) - 4} more" if len(shared) > 4 else "") + "."})
    if len(cols) > 2:  # with three or more bills, also say which pairs share codes the whole set doesn't
        for i, a in enumerate(cols):
            for j in range(i + 1, len(cols)):
                pair = sorted((code_sets[i] & code_sets[j]) - set(shared))
                if pair:
                    out.append({"kind": "converge", "text": f"{a['name']} and {cols[j]['name']} both carry "
                                + ", ".join(pair[:5]) + (f" and {len(pair) - 5} more" if len(pair) > 5 else "") + "."})
    heads = {c["headline"]["code"] for c in cols if c["headline"]["code"]}
    if len(heads) == 1 and len(cols) == sum(bool(c["headline"]["code"]) for c in cols):
        h = heads.pop()
        out.append({"kind": "converge", "text": f"{both} have the same headline code, {h}" + (f" ({titles[h]})" if titles.get(h) else "") + "."})
    statuses = {c["status"] for c in cols}
    if len(statuses) > 1:
        out.append({"kind": "diverge", "text": "They differ in status: " + "; ".join(f"{c['name']} is {c['status'].lower()}" for c in cols) + "."})
    places = {c["jurisdiction"] for c in cols}
    if len(places) > 1:
        out.append({"kind": "diverge", "text": "They come from different jurisdictions (" + ", ".join(sorted(places)) + "), so their reach and level of authority differ."})
    only = []
    for c, s in zip(cols, code_sets):
        others = set().union(*(o for o in code_sets if o is not s))
        mine = sorted(s - others)
        if mine:
            only.append(f"{c['name']} alone carries {', '.join(mine[:5])}" + (f" and {len(mine) - 5} more" if len(mine) > 5 else ""))
    if only:
        out.append({"kind": "diverge", "text": "; ".join(only) + "."})
    flagged = [c for c in cols if c["flagged"]]
    if flagged:
        out.append({"kind": "review", "text": "Open readings to weigh: " + "; ".join(
            f"{c['name']} has {c['flagged']} flagged reading{'s' if c['flagged'] != 1 else ''}" for c in flagged)
            + ". For a person to decide; not a conclusion."})
    return out


# Review queue ------------------------------------------------------------------------------

def review_cases(state: service.AppState) -> dict:
    """The open cases, light enough to list them all: {cases: [...], decided: n}. A case is one
    flagged reading set (a provision's hand-written readings, or one TORF set); its full card comes
    from review_case."""
    from navigator.slice.ontology import iri

    g = state.graph
    index = {r["id"]: r for r in bills_index(state)["bills"]}
    cases = []
    for pid, sets in _open_sets(state).items():
        b = index.get(bill_of(pid), {})
        node = iri(pid)
        section, heading = str(g.value(node, NAV.sectionLabel) or ""), str(g.value(node, NAV.heading) or "")
        for f in sets:
            st = f.get("set")
            if st:
                text = str(g.value(node, NAV.text) or "")[st["start"]:st["end"]]
                question = f"How should this sentence be read? It turns on {st['about']}." if st.get("about") \
                    else "How should this sentence be read?"
                summary, n, kind = text[:220] + ("…" if len(text) > 220 else ""), len(st["readings"]), "torf"
            else:
                question, summary, n, kind = "Which reading does the text support?", f["label"], len(f["readings"]), "placeholder"
            cases.append({"id": f["review_id"], "kind": kind, "provision": pid, "bill_id": bill_of(pid),
                          "bill": b.get("name", bill_of(pid)), "jurisdiction": b.get("jurisdiction_label", ""),
                          "status": b.get("status", ""), "section": section, "heading": heading,
                          "question": question, "summary": summary, "readings": n})
    cases.sort(key=lambda c: (c["jurisdiction"] != "U.S. federal", c["jurisdiction"], service._natural(c["bill"]),
                              service._natural(c["section"]), c["id"]))
    return {"cases": cases, "decided": len(decisions(state))}


def review_case(state: service.AppState, case_id: str) -> dict | None:
    """One open case's full card: the queue item (service.review_item) plus its bill's sections, so
    the reviewer can tick the ones that support the decision."""
    it = service.review_item(state, case_id)
    if it is None:
        return None
    pid = case_id.split("#", 1)[0]
    d = service.bill_detail(state, bill_of(pid)) or {"provisions": []}
    row = next((r for r in bills_index(state)["bills"] if r["id"] == bill_of(pid)), {})
    return {**it, "provision": pid, "bill_id": bill_of(pid), "bill": row.get("name", ""), "status": row.get("status", ""),
            "jurisdiction": row.get("jurisdiction_label", ""),
            "sections": [{"id": p["id"], "section": p["section"], "heading": p["heading"]} for p in d["provisions"]]}


def decisions(state: service.AppState) -> list[dict]:
    """Every recorded decision (data/decisions.jsonl, or DECISIONS_PATH), newest first, with its bill."""
    if not state.decisions_path.exists():
        return []
    index = {r["id"]: r for r in bills_index(state)["bills"]}
    out = []
    for line in state.decisions_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            b = index.get(bill_of(rec["provision"]), {})
            out.append({**rec, "bill": b.get("name", ""), "bill_id": bill_of(rec["provision"])})
    return out[::-1]


# What's Changed ----------------------------------------------------------------------------
# Movement is read from each bill's dates in the graph (latest official action, introduction);
# the pipeline keeps no per-bill history. "Why it matters" is built per reader from facts the
# graph holds (codes, status, the parties a bill names, its pitch), so it never says more than
# the record does and never tells the reader what to do.

ARBITRATION_CODES = ("H05", "H06", "E04")  # adjudication and arbitration; evidence and filings; privilege
READERS = ("aaa", "lawyer", "arbitrator", "aide")
CHANGE_TYPES = {"law": "Became law", "vetoed": "Vetoed", "failed": "Died", "pending": "Status change"}


def _date(v) -> str:
    s = str(v or "")[:10]
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) and not s.startswith("0000") else ""


def changes(state: service.AppState, days: int = 30, today: date | None = None) -> dict:
    """{items, counts, since, days}: every bill whose latest action (or introduction) falls in the
    last `days` days, newest first, each with a "why" line and a rank for every reader."""
    today = today or date.today()
    since = (today - timedelta(days=days)).isoformat()
    key = (days, today.isoformat())
    memo = state.__dict__.setdefault("_changes", {})
    if key in memo:
        return memo[key]
    from navigator.slice.ontology import iri

    g = state.graph
    titles = A.code_titles(g)
    picked = []
    for b in bills_index(state)["bills"]:
        node = iri(b["id"])
        latest, intro = _date(b["latest_date"]), _date(g.value(node, NAV.introducedDate))
        st = ST.bill_status(b["latest_action"])
        if latest and latest >= since and latest <= today.isoformat():
            kind = "Introduced" if st == "pending" and latest == intro else CHANGE_TYPES[st]
            picked.append((b, kind, latest))
        elif intro and since <= intro <= today.isoformat():
            picked.append((b, "Introduced", intro))
    ans = A.Answer("changes", {"type": "summary"})
    if picked:
        A._comparison(ans, state, [b["id"] for b, _, _ in picked], [])
    cells = {r["bill_id"]: r["cells"] for r in ans.grid}
    items = []
    for b, kind, when in picked:
        c = cells.get(b["id"], {})
        actors = [a["value"] for a in c.get("actors", [])][:3]
        effects = [f"{force_label(e['force'])} ({e['count']})" for e in c.get("legal_effect", [])][:2]
        arb = [k for k in b["codes"] if k in ARBITRATION_CODES]
        first = (c.get("final_topic") or [{}])[0].get("cite") or next(iter(_first_provisions(state, b["id"])), "")
        items.append({"id": f"{b['id']}@{when}", "type": kind, "date": when, "bill_id": b["id"], "bill": b["name"],
                      "jurisdiction": b["jurisdiction_label"], "status": b["status"], "what": b["latest_action"] if kind != "Introduced" else b["title"],
                      "pitch": b["pitch"], "codes": b["codes"][:6], "cite": first,
                      "why": _why(b, kind, arb, actors, effects, titles),
                      "rank": _rank(b, kind, arb)})
    items.sort(key=lambda x: x["date"], reverse=True)
    counts = {}
    for it in items:
        counts[it["type"]] = counts.get(it["type"], 0) + 1
    out = {"items": items, "counts": counts, "since": since, "days": days, "today": today.isoformat(),
           "open_cases": sum(r["flagged"] for r in bills_index(state)["bills"])}
    memo[key] = out
    return out


def _first_provisions(state, bill_id: str) -> list[str]:
    d = service.bill_detail(state, bill_id)
    return [p["id"] for p in (d or {}).get("provisions", [])]


def _why(b: dict, kind: str, arb: list[str], actors: list[str], effects: list[str], titles: dict) -> dict:
    where = "Congress" if b["jurisdiction"] == "US-federal" else b["jurisdiction_label"]
    moved = {"Became law": f"Now law in {where}", "Vetoed": f"Vetoed in {where}", "Died": f"No longer moving in {where}",
             "Status change": f"Moved in {where}; still pending", "Introduced": f"New in {where}; just introduced"}[kind]
    arb_line = "; ".join(f"{k} ({titles[k]})" if titles.get(k) else k for k in arb)
    names = ", ".join(actors) if actors else "no specific party"
    return {
        "aaa": f"{moved}. " + (f"Carries arbitration-related codes: {arb_line}." if arb
                               else "Carries none of the arbitration codes (H05, H06, E04); part of the wider landscape."),
        "lawyer": f"{moved}. Names {names}." + (f" What its provisions do: {', '.join(effects)}." if effects else ""),
        "arbitrator": (f"Reaches arbitration and procedure ({arb_line})." if arb
                       else "No arbitration, evidence or privilege code; unlikely to reach arbitral procedure directly.")
                      + f" {moved}.",
        "aide": (b["pitch"] + " " if b["pitch"] else "") + f"Cite as {b['name']} ({b['jurisdiction_label']}, session {b['session']}).",
    }


def _rank(b: dict, kind: str, arb: list[str]) -> dict:
    """Higher first; ties fall back to the date. Arbitration codes count most for AAA staff and
    arbitrators, enactment most for lawyers; legal aides see the newest first."""
    weight = {"Became law": 3, "Status change": 2, "Vetoed": 2, "Died": 1, "Introduced": 1}[kind]
    return {"aaa": weight + 4 * bool(arb), "lawyer": weight + 2 * (kind == "Became law") + bool(arb),
            "arbitrator": 6 * bool(arb) + weight, "aide": 0}


# Data -------------------------------------------------------------------------------------

def data_status(state: service.AppState) -> dict:
    """What the Data screen shows: what's loaded (by jurisdiction), the graph version, recent
    pipeline runs, API use this month, and the sources with their credits."""
    rows = bills_index(state)["bills"]
    by = {}
    for r in rows:
        j = by.setdefault(r["jurisdiction_label"], {"jurisdiction": r["jurisdiction_label"], "bills": 0, "sections": 0,
                                                   "law": 0, "pending": 0, "other": 0})
        j["bills"] += 1
        j["sections"] += r["sections"]
        j["law" if r["status"] == "Law" else "pending" if r["status"] == "Pending" else "other"] += 1
    root = service.ROOT
    version = {}
    try:
        version = json.loads((root / "data" / "graph.version").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    runs = []
    for f in sorted((root / "data" / "pipeline" / "logs").glob("run-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:6]:
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        runs.append({"id": r.get("run_id"), "started": r.get("started"), "finished": r.get("finished"), "dry_run": r.get("dry_run"),
                     "sources": sorted(r.get("sources", {})), "fetched": r.get("fetched"), "bills_updated": r.get("bills_updated"),
                     "failures": len(r.get("failures") or []), "graph_version": (r.get("exported") or {}).get("version")})
    usage = []
    db = root / "data" / "pipeline" / "state.db"
    if db.exists():
        import sqlite3
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            month = date.today().strftime("%Y-%m")
            usage = [{"source": s, "queries": q} for s, q in
                     con.execute("SELECT source, queries FROM api_usage WHERE month = ? ORDER BY source", (month,))]
        except sqlite3.Error:
            usage = []
        finally:
            con.close()
    return {"graph": {"file": state.graph_file, "version": version.get("version"), "exported_at": version.get("exported_at"),
                      "bills": len(rows), "sections": sum(r["sections"] for r in rows),
                      "codes_only": state.codes_only, "tonal": state.torf is not None,
                      "pitches": len(state.pitches or {}), "decisions": len(decisions(state))},
            "jurisdictions": sorted(by.values(), key=lambda j: (j["jurisdiction"] != "U.S. federal", j["jurisdiction"])),
            "runs": runs, "api_usage": usage,
            "sources": [
                {"name": "GovInfo and Congress.gov", "covers": "Federal bill text, status and actions", "credit": "U.S. government works, public domain"},
                {"name": "LegiScan", "covers": "State bills (API)", "credit": "LegiScan data, CC BY 4.0 (legiscan.com)"},
                {"name": "Open States (Plural)", "covers": "State bill text (bulk downloads) and status (API)",
                 "credit": "Data from Open States (openstates.org), a Plural project"},
            ]}
