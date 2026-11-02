"""Templated answers (provider "none"): one sentence per computed fact, filled from the table
answer.ask built with pandas. Every sentence ends with [cite:<provision-id>]; a sentence that
names several bills cites each of them.

Profiles change what each sentence adds, never the facts:
  gr      Government relations: the bill's latest action
  legal   Legal: the provision's legal-effect cues (restricts, requires, ...)
  tl      Thought leadership: when the bill was introduced
"""

from __future__ import annotations

from navigator.slice import labels as L
from navigator.slice.ontology import NAV, iri

PROFILES = {"gr": "Government relations", "legal": "Legal", "tl": "Thought leadership"}

# Legal-effect (deontic) categories in plain words; the internal names ("generative") read
# like AI terms to a person.
FORCE_LABELS = {"obligative": "requires", "restrictive": "prohibits or restricts",
                "generative": "creates rights or powers", "extinctive": "ends or repeals",
                "constraintive": "sets conditions", "clarificative": "defines or clarifies",
                "non_binding": "non-binding", "amendatory": "amends existing law"}


# Most telling first when a sentence lists only some cues.
FORCE_ORDER = ["restrictive", "obligative", "generative", "constraintive", "extinctive", "amendatory",
               "clarificative", "non_binding"]


def force_label(force: str) -> str:
    return FORCE_LABELS.get(force, force.replace("_", " "))


def _codes(labels: list[dict], titles: dict[str, str]) -> str:
    """"Plain label (H05, pending review)" when labels are loaded; else "H05 title"."""
    parts = []
    for l in labels:
        pending = ", pending review" if l["status"] == "pending_review" else ""
        if L.enabled():
            parts.append(f"{L.label(l['code'])} ({l['code']}{pending})")
            continue
        title = titles.get(l["code"], "")
        parts.append(f"{l['code']}{' ' + title if title else ''}{' (pending review)' if pending else ''}")
    return ", ".join(parts)


def _extra(f: dict, state, profile: str) -> str:
    g = state.graph
    if f.get("kind") in ("landscape", "companion", "closest", "recent", "recent_bill"):
        return ""  # counts across bills or a pair of bills: one bill's details would mislead
    if profile == "gr" and f.get("bill_id"):
        action = g.value(iri(f["bill_id"]), NAV.latestAction)
        when = g.value(iri(f["bill_id"]), NAV.latestActionDate)
        return f" Latest action{f' ({when})' if when else ''}: {str(action).rstrip('.')}" if action else ""
    if profile == "legal" and f.get("cite"):
        if f.get("kind") == "comparison":
            return ""  # the comparison sentence already lists the bill's cues
        forces = sorted({str(g.value(d, NAV.deonticForce)) for d in g.objects(iri(f["cite"]), NAV.hasDeonticTag)},
                        key=lambda x: (FORCE_ORDER.index(x) if x in FORCE_ORDER else len(FORCE_ORDER), x))
        if not forces:
            return ""
        more = f" and {len(forces) - 3} more" if len(forces) > 3 else ""
        return f" Legal effect: {', '.join(force_label(x) for x in forces[:3])}{more}"
    if profile == "tl" and f.get("bill_id"):
        month = g.value(iri(f["bill_id"]), NAV.introducedMonth)
        return f" Introduced {month}" if month else ""
    return ""


def sentence(f: dict, state, profile: str, titles: dict[str, str]) -> str:
    kind = f.get("kind")
    cite = " ".join(f"[cite:{c}]" for c in [f["cite"], *(f.get("also", []) if kind in ("landscape", "companion", "recent", "place")
                                                            else [])])
    where = f"{f.get('bill', '')} {f.get('section', '')}".strip()
    heading = f" ({f['heading']})" if f.get("heading") else ""
    if kind == "trend":
        bills = ", ".join(f"{b} [cite:{p}]" for b, p in zip(f["bills"], f["cites"]))
        return f"{f['month']}: {f['count']} bill(s) introduced on this subject: {bills}."
    if kind == "comparison":
        forces = ", ".join(f"{force_label(c['force'])} ({c['count']})" for c in f.get("legal_effect", [])) or "none"
        head = f.get("final_topic") or "none"
        head_title = titles.get(head, "")
        text = (f"{f['bill']} ({f.get('title', '')}) has final topic {head}{' ' + head_title if head_title else ''}; "
                f"topics {', '.join(f.get('topics', [])) or 'none'}; legal effect {forces}")
    elif kind == "topic":
        text = f"{where}{heading} is labeled {_codes(f.get('labels', []), titles)}"
        if f.get("wording"):
            text += "; it uses arbitration impact wording " + ", ".join(f'"{w["quote"]}"' for w in f["wording"])
    elif kind == "impact":
        w = f.get("wording", [])
        text = (f"{where}{heading} addresses arbitration and uses "
                + "; ".join(f'"{x["quote"]}" ({x["group"]}, {x["impact"].lower()} impact)' for x in w))
    elif kind == "concept":
        text = f"{where}{heading} mentions " + ", ".join(f'"{t}"' for t in f.get("terms", [])[:4])
    else:
        text = f.get("fact", where).rstrip(".")
    extra = _extra(f, state, profile)
    return f"{text}.{extra + '.' if extra else ''} {cite}"


MAX_SENTENCES = 6  # longer answers read as a dump; answer.ask's closing line names the other bills


def narrate(facts: list[dict], state, profile: str = "legal") -> list[str]:
    from navigator.slice.answer import code_titles
    titles = code_titles(state.graph)
    if not any(f.get("kind") in ("landscape", "trend", "comparison", "companion", "recent") for f in facts):
        facts = facts[:MAX_SENTENCES]
    return [sentence(f, state, profile if profile in PROFILES else "legal", titles) for f in facts]
