"""Landscape answers: what a set of provisions looks like across the loaded bills.

For a subject (topic codes, vocabulary concepts, retrieved sections) or for everything loaded:
bills by topic, status stage, chamber and month introduced; the top bills; and the split between
provisions that restrict (prohibit, require, set conditions) and ones that enable (create rights
or powers), split three ways: restrictive only, enabling only, and both (split_effect). Each count comes with the provisions behind it, so every sentence about it can cite
them; the numbers themselves go to the UI as chart data.
"""

from __future__ import annotations

import re
from collections import defaultdict

from rdflib import RDF, RDFS

from navigator.slice import status as ST
from navigator.slice.ontology import NAV, iri

RESTRICT = {"restrictive", "obligative", "constraintive"}
ENABLE = {"generative"}
SPLIT = ("restrictive", "enabling", "both")  # a provision that restricts and enables counts once, as both


def split_of(forces) -> str | None:
    """"restrictive", "enabling", "both", or None (neither: defines, amends, non-binding ...)."""
    r, e = bool(set(forces) & RESTRICT), bool(set(forces) & ENABLE)
    return "both" if r and e else "restrictive" if r else "enabling" if e else None


def effect_phrase(counts: dict[str, int]) -> str:
    """{"restrictive": 12, "enabling": 5, "both": 3} -> "12 restrictive, 5 enabling, 3 both"."""
    parts = [f"{counts.get(k, 0)} {k}" for k in SPLIT if counts.get(k)]
    return ", ".join(parts) if parts else "No restricting or enabling sections"


def split_effect(g, provisions: list[str]) -> dict[str, list[str]]:
    """{restrictive, enabling, both: [provision ids]} from each provision's legal-effect tags."""
    out = {k: [] for k in SPLIT}
    for pid in provisions:
        k = split_of({str(g.value(d, NAV.deonticForce)) for d in g.objects(iri(pid), NAV.hasDeonticTag)})
        if k:
            out[k].append(pid)
    return out
STAGES = ["Introduced", "Reported by committee", "Passed one chamber", "Passed both chambers", "Enacted",
          "Vetoed", "Failed"]
STOPPED = {"Vetoed", "Failed"}


def stage(latest_action: str) -> str:
    """Furthest step a bill's latest action shows: Congress.gov wording first, then the status rules
    (status.py), so a state bill "Chaptered by Secretary of State" is Enacted and "Vetoed by
    Governor" is Vetoed instead of reading as introduced."""
    t = (latest_action or "").lower()
    if "became public law" in t or "signed by president" in t:
        return "Enacted"
    st = ST.bill_status(latest_action)
    if st != "pending":
        return {"law": "Enacted", "vetoed": "Vetoed", "failed": "Failed"}[st]
    if "presented to president" in t or "cleared for white house" in t or "resolving differences" in t:
        return "Passed both chambers"
    if re.search(r"passed (the )?(senate|house)|received in the (senate|house)|agreed to in the (senate|house)"
                 r"|passed/agreed to", t):
        return "Passed one chamber"
    if "reported" in t or ("placed on" in t and "calendar" in t):
        return "Reported by committee"
    return "Introduced"


def scope_all(g, jurisdictions=None, labeled: bool = True) -> list[str]:
    """Every provision with a topic label that wasn't rejected, in `jurisdictions` (codes such as
    "US-CO"; None: all). labeled=False: every AI section, labeled or not, for counts of bills."""
    out = []
    wanted = set(jurisdictions) if jurisdictions is not None else None
    for bill in g.subjects(RDF.type, NAV.Bill):
        if wanted is not None and str(g.value(g.value(bill, NAV.hasJurisdiction), NAV.jurisdictionCode)) not in wanted:
            continue
        for p in g.objects(bill, NAV.hasProvision):
            if not labeled or any(str(g.value(a, NAV.status)) != "rejected" for a in g.objects(p, NAV.assignment)):
                out.append(str(g.value(p, NAV.nodeId)))
    return sorted(set(out))


def compute(g, provisions: list[str], include_pending: bool = True) -> dict:
    """Counts over `provisions` (ids). Each bucket keeps its bills and up to 3 example provisions."""
    bills: dict[str, dict] = {}
    by = {k: defaultdict(lambda: {"bills": set(), "provs": []}) for k in ("topic", "stage", "chamber", "month")}
    effect = {"restrict": [], "enable": []}
    per_bill = defaultdict(list)
    for pid in provisions:
        p = iri(pid)
        b = g.value(p, NAV.partOf) or next(g.subjects(NAV.hasProvision, p), None)
        if b is None:
            continue
        bid = str(g.value(b, NAV.nodeId))
        if bid not in bills:
            bills[bid] = {"id": bid, "bill": str(g.value(b, RDFS.label)), "title": str(g.value(b, NAV.title) or ""),
                          "chamber": str(g.value(b, NAV.chamber) or ""),
                          "month": str(g.value(b, NAV.introducedMonth) or ""),
                          "stage": stage(str(g.value(b, NAV.latestAction) or ""))}
        per_bill[bid].append(pid)
        info = bills[bid]
        for key, val in (("stage", info["stage"]), ("chamber", info["chamber"]), ("month", info["month"])):
            if val:
                _add(by[key][val], bid, pid)
        for a in g.objects(p, NAV.assignment):
            status = str(g.value(a, NAV.status))
            if status == "rejected" or (status != "accepted" and not include_pending):
                continue
            _add(by["topic"][str(g.value(a, NAV.topic)).rsplit("/", 1)[1]], bid, pid)
        forces = {str(g.value(d, NAV.deonticForce)) for d in g.objects(p, NAV.hasDeonticTag)}
        if forces & RESTRICT:
            effect["restrict"].append(pid)
        if forces & ENABLE:
            effect["enable"].append(pid)

    def table(key, order=None):
        rows = [{"key": k, "bills": sorted(v["bills"]), "count": len(v["bills"]), "provisions": v["provs"][:5]}
                for k, v in by[key].items()]
        if order:
            return sorted(rows, key=lambda r: order.index(r["key"]) if r["key"] in order else len(order))
        return sorted(rows, key=lambda r: (-r["count"], r["key"]))

    top = sorted(per_bill, key=lambda b: (-len(per_bill[b]), -len({t for t in _topics(g, per_bill[b])}), bills[b]["bill"]))
    # House and Senate versions of the same bill: one policy development, not two.
    pairs = sorted({tuple(sorted((bid, str(g.value(c, NAV.nodeId))))) for bid in bills
                    for c in g.objects(iri(bid), NAV.companionOf) if str(g.value(c, NAV.nodeId)) in bills})
    return {
        "bills": len(bills), "provisions": len(provisions), "companion_pairs": [list(p) for p in pairs],
        "by_topic": table("topic"), "by_stage": table("stage", STAGES), "by_chamber": table("chamber"),
        "by_month": sorted(table("month"), key=lambda r: r["key"]),
        "top_bills": [{**bills[b], "provisions": per_bill[b][:3], "matches": len(per_bill[b]),
                       "topics": sorted(_topics(g, per_bill[b]))} for b in top[:5]],
        "effect": {k: {"provisions": len(v), "bills": len({_bill_of(g, p) for p in v}), "examples": v[:5]}
                   for k, v in {**effect, **split_effect(g, provisions)}.items()},
        "bill_info": bills,
    }


def _add(bucket: dict, bid: str, pid: str) -> None:
    bucket["bills"].add(bid)
    if pid not in bucket["provs"] and len(bucket["provs"]) < 5 and all(not p.startswith(bid + "/") for p in bucket["provs"]):
        bucket["provs"].append(pid)  # examples from different bills


def _topics(g, provisions) -> set[str]:
    return {str(g.value(a, NAV.topic)).rsplit("/", 1)[1] for p in provisions for a in g.objects(iri(p), NAV.assignment)
            if str(g.value(a, NAV.status)) != "rejected"}


def _bill_of(g, pid: str) -> str:
    p = iri(pid)
    b = g.value(p, NAV.partOf) or next(g.subjects(NAV.hasProvision, p), None)
    return str(g.value(b, NAV.nodeId)) if b is not None else ""


def facts(data: dict, subject: str, label=lambda c: c, where: str = "") -> list[tuple[list[str], dict]]:
    """(example provisions, fact) pairs that read as one plain-language paragraph: how much activity
    there is, what it clusters around, how far it has got, which chamber leads, whether it leans
    toward restricting or enabling, when it happened, and the bills most on point. Every judgment
    word comes from a stated threshold on the counts. The caller cites a fact to its first example
    not already used as another fact's main cite, plus the rest. `where` names the jurisdictions
    counted ("Colorado", "U.S. federal"; "" when everything loaded is)."""
    out = []
    loaded = f"loaded {where} " if where else "loaded "
    b, n = data["bills"], data["provisions"]
    if not b:
        return out

    def fact(examples, text, **extra):
        out.append((list(dict.fromkeys(examples)), {"kind": "landscape", "fact": text, **extra}))

    first = [r["provisions"][0] for r in data["top_bills"]]
    pairs = data.get("companion_pairs", [])
    distinct = (f" Counting each House–Senate companion pair once ({_n(len(pairs), 'pair', 'pairs')}), that is "
                f"{b - len(pairs)} distinct policy developments.") if pairs else ""
    if subject:
        fact(first, f"{_n(b, loaded + 'bill deals', loaded + 'bills deal')} with {subject}, across "
                    f"{_n(n, 'provision', 'provisions')}.{distinct}")
    else:
        fact(first, f"Across the {b} {loaded}AI bills, {n} provisions carry a topic label.{distinct}")

    top = data["by_topic"][:3]
    if top:
        fact([p for r in top for p in r["provisions"]],
             f"The work clusters around {_join([label(r['key']) for r in top])}, which cover "
             f"{_join([str(r['count']) for r in top])} of these bills.", codes=[r["key"] for r in top])

    stages = {r["key"]: r["count"] for r in data["by_stage"]}
    early = stages.get("Introduced", 0)
    moved = {k: v for k, v in stages.items() if k != "Introduced"}
    provs = [p for r in data["by_stage"] for p in r["provisions"][:2]]
    if early == b:
        text = f"All of it is early-stage: none of the {b} bills has moved past committee."
    elif early / b >= 0.75:
        text = (f"Most of it is early-stage: {early} of the {b} bills are still in committee, while "
                f"{_join([_stage_phrase(k, v) for k, v in moved.items()])}.")
    else:
        ahead = sum(v for k, v in moved.items() if k not in STOPPED)  # a failed bill didn't advance
        text = (f"{'It is moving: ' if ahead else ''}{ahead} of the {b} bills have advanced; "
                f"{_join([_stage_phrase(k, v) for k, v in moved.items()])}.")
    fact(provs, text)

    ch = {r["key"]: r for r in data["by_chamber"]}
    if len(ch) == 2:
        (a, ra), (c, rc) = sorted(ch.items(), key=lambda kv: -kv[1]["count"])
        if ra["count"] == rc["count"]:
            text = f"Activity is split evenly between the chambers ({ra['count']} bills each)."
        else:
            lead = "far more active" if ra["count"] >= 2 * rc["count"] else "more active"
            text = f"The {a} is {lead}, with {ra['count']} bills to the {c}'s {rc['count']}."
        fact(ra["provisions"][:2] + rc["provisions"][:2], text)

    e = data["effect"]
    r_, e_ = e["restrict"]["provisions"], e["enable"]["provisions"]
    if r_ or e_:
        if r_ >= 1.5 * max(e_, 1):
            tone = "The provisions lean toward restriction"
        elif e_ >= 1.5 * max(r_, 1):
            tone = "The provisions lean toward enabling"
        else:
            tone = "The provisions are fairly balanced"
        ro, eo, both = (e[k]["provisions"] for k in SPLIT)
        fact(e["restrictive"]["examples"][:2] + e["enabling"]["examples"][:2] + e["both"]["examples"][:2],
             f"{tone}: {ro} only restrict (prohibit, require or set conditions), {eo} only enable (create "
             f"rights or powers), and {both} do both.")

    months = data["by_month"]
    if len(months) >= 3:
        peak = max(months, key=lambda r: r["count"])
        recent = months[-3:]
        k = sum(r["count"] for r in recent)
        text = (f"Introductions peaked in {_month(peak['key'])} with {_n(peak['count'], 'bill', 'bills')}; the "
                f"latest {_n(k, 'bill', 'bills')} arrived between {_month(recent[0]['key'])} and "
                f"{_month(recent[-1]['key'])}.")
        fact(peak["provisions"] + [p for r in recent for p in r["provisions"][:1]], text)

    top_bills = data["top_bills"][:3]
    if len(top_bills) > 1:  # names several bills, so it cites one provision of each
        fact([p for r in top_bills for p in r["provisions"]],
             "The bills most on point are " + _join([f"{r['bill']} ({_n(r['matches'], 'provision', 'provisions')})"
                                                     for r in top_bills]) + ".",
             per_bill=[r["provisions"] for r in top_bills])
    return out


def _stage_phrase(stage: str, count: int) -> str:
    verb = "has" if count == 1 else "have"
    return {"Reported by committee": f"{count} {verb} been reported by committee",
            "Passed one chamber": f"{count} {verb} passed one chamber",
            "Passed both chambers": f"{count} {verb} passed both chambers",
            "Enacted": f"{count} {verb} become law", "Vetoed": f"{count} {'was' if count == 1 else 'were'} vetoed",
            "Failed": f"{count} {'was' if count == 1 else 'were'} stopped (died or failed)"}.get(stage, f"{count} {verb} reached: {stage.lower()}")


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _month(key: str) -> str:
    import calendar
    try:
        y, m = key.split("-")
        return f"{calendar.month_name[int(m)]} {y}"
    except ValueError:
        return key

def chart(data: dict, label=lambda c: c) -> dict:
    """The JSON the UI charts: no provision text, just counts and plain names."""
    return {"bills": data["bills"], "provisions": data["provisions"],
            "by_topic": [{"code": r["key"], "label": label(r["key"]), "count": r["count"]} for r in data["by_topic"][:8]],
            "by_stage": [{"label": r["key"], "count": r["count"]} for r in data["by_stage"]],
            "by_chamber": [{"label": r["key"], "count": r["count"]} for r in data["by_chamber"]],
            "by_month": [{"label": r["key"], "count": r["count"]} for r in data["by_month"]],
            "effect": {k: v["provisions"] for k, v in data["effect"].items()},
            "top_bills": [{"bill": r["bill"], "title": r["title"], "matches": r["matches"], "id": r["id"]}
                          for r in data["top_bills"]]}

