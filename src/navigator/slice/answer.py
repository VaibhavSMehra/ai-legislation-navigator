"""Answer a question: route -> resolve slots -> SPARQL template -> pandas -> narrate -> verify.

Rules:
- Jurisdiction is always a parameter. Requested jurisdictions are matched against what the
  loaded data contains; anything not loaded gets a note built from the data ("Only U.S. federal
  bills are loaded so far"), never from hardcoded text.
- A missing required slot gets one follow-up question instead of a guess; slots with a stated
  default (jurisdiction = everything loaded, window = the loaded sessions) are filled and shown.
- A question about arbitration or dispute resolution also searches the arbitration impact terms
  (vocabulary section 10), so bills that limit arbitration of AI claims surface even without an
  arbitration topic label; otherwise only terms whose code area falls under the subject codes.
- Numbers come from pandas over query results; the model only narrates them. The verifier drops
  every sentence without a [cite:<node-id>] naming a fact it was given, and every sentence that
  names a loaded bill without citing that bill (a cite counts for a bill when it is the bill's
  node or one of its provisions). Bill names come from the loaded data, not a fixed pattern.
- If the kept sentences leave out a bill that has a cited fact, a closing line written from the
  facts (not by the model) names it with its citation, so no matched bill is silently missing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import yaml
from rdflib import RDF, RDFS, SKOS

from navigator.slice import arbitration as arb
from navigator.slice import queries as Q
from navigator.slice.ontology import AAA, NAV, iri

ROOT = Path(__file__).resolve().parents[3]
CITE = re.compile(r"\[cite:([^\]\s]+)\]")
REQUEST_TYPES = ["lookup", "comparison", "trend"]


@dataclass
class Answer:
    question: str
    route: dict
    jurisdictions_searched: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    follow_up: str = ""
    table: pd.DataFrame | None = None
    sentences: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    citations: dict[str, dict] = field(default_factory=dict)
    readings: dict[str, list[dict]] = field(default_factory=dict)  # provision id -> readings (placeholder)


def code_titles(g) -> dict[str, str]:
    out = {}
    for c in g.subjects(RDF.type, NAV.AAACode):
        code, title = g.value(c, SKOS.notation), g.value(c, SKOS.prefLabel)
        if code and title:
            out[str(code)] = str(title)
    return dict(sorted(out.items()))


def resolve_jurisdictions(requested: list[str], loaded: list[str], names: dict) -> tuple[list[str], list[str]]:
    """(loaded codes to search, requested codes or groups that aren't loaded)."""
    if not requested:
        return list(loaded), []
    alias = {a.lower(): code for code, als in names["aliases"].items() for a in als}
    alias.update({n.lower(): code for code, n in names["states"].items()})
    search, missing = [], []
    for r in requested:
        key = r.strip().lower()
        if key in (w.lower() for w in names["any_state"]):
            states = [c for c in names["states"] if c in loaded]
            search += states
            if not states:
                missing.append("state")
            continue
        code = alias.get(key) or (r if r in loaded else None)
        if code and code in loaded:
            search.append(code)
        else:
            missing.append(code or r)
    return sorted(set(search)), missing


def _loaded_label(ctx) -> str:
    labels = [ctx.config["jurisdictions"].get(j, {}).get("label", j) for j in ctx.jurisdictions]
    return " and ".join(labels)


def subject_codes(route: dict, titles: dict[str, str]) -> list[str]:
    """Router codes that exist; if none, codes whose title shares a keyword (deterministic fallback)."""
    codes = [c for c in route.get("codes", []) if c in titles]
    if codes:
        return codes
    words = {w for k in route.get("keywords", []) + [route.get("subject", "")] for w in re.findall(r"[a-z]{5,}", k.lower())}
    return [c for c, t in titles.items() if words & set(re.findall(r"[a-z]{5,}", t.lower())) and len(c) == 3]


def ask(question: str, ctx, tasks) -> Answer:
    titles = code_titles(ctx.graph)
    route = tasks.route(question, "\n".join(f"{c}: {t}" for c, t in titles.items()), REQUEST_TYPES) or {}
    ans = Answer(question, route)
    names = yaml.safe_load((ROOT / "config" / "jurisdiction_names.yaml").read_text(encoding="utf-8"))
    search, missing = resolve_jurisdictions(route.get("jurisdictions", []), ctx.jurisdictions, names)
    ans.jurisdictions_searched = search
    if missing:
        ans.notes.append(f"Only {_loaded_label(ctx)} bills are loaded so far ({len(ctx.bills)} bills); "
                         f"{', '.join(sorted(set(missing)))} bills aren't loaded yet.")
    if not route.get("jurisdictions"):
        ans.notes.append(f"No jurisdiction named: searched everything loaded ({_loaded_label(ctx)}).")
    if not search:
        return ans

    kind = route.get("type", "lookup")
    codes = subject_codes(route, titles)
    concepts = sorted({m.concept_id for k in route.get("keywords", []) for m in ctx.matcher._raw(k)})
    terms = Q.impact_terms(ctx.graph, codes, all_terms=about_arbitration(question, route)) if kind == "lookup" else None
    if kind in ("lookup", "trend") and not codes and not concepts and (terms is None or terms.empty):
        ans.follow_up = route.get("missing") or "Which topic should I look for? (for example, a taxonomy code or a term like 'deepfakes')"
        return ans

    if kind == "comparison":
        bill_ids = _bill_ids(route.get("bills", []), ctx)
        if len(bill_ids) < 2:
            ans.follow_up = "Which bills should I compare? Name at least two (for example, H.R. 6266 and S. 3193)."
            return ans
        _comparison(ans, ctx, bill_ids, codes)
    elif kind == "trend":
        sessions = sorted({b["session"] for b in ctx.bills if b["jurisdiction"] in search})
        ans.notes.append(f"Window: month introduced within session(s) {', '.join(sessions)}.")
        _trend(ans, ctx, search, sessions, codes)
    else:
        _lookup(ans, ctx, search, codes, concepts, terms, enacted_only=route.get("status") == "enacted")

    facts = ans.citations
    sentences = tasks.narrate(question, [{"cite": k, "fact": v["fact"]} for k, v in facts.items()]) if facts else []
    valid = set(facts) | {i for v in facts.values() for i in v.get("also", [])}
    bills = {b["bill"]: b["id"] for b in ctx.bills}
    ans.sentences, ans.rejected = verify(sentences, valid, bills)
    if facts and not ans.sentences:  # model gave nothing usable: fall back to the facts themselves
        ans.sentences = [f"{v['fact']} [cite:{k}]" for k, v in list(facts.items())[:6]]
    if line := missed_bills_line(ans.sentences, facts, bills):
        ans.sentences.append(line)
    return ans


def _bill_of(node_id: str, bill_ids) -> str | None:
    return next((b for b in bill_ids if node_id == b or node_id.startswith(b + "/")), None)


def missed_bills_line(sentences: list[str], facts: dict[str, dict], bills: dict[str, str]) -> str:
    """A closing sentence naming each cited bill that no kept sentence cites ("" if none)."""
    ids = set(bills.values())
    covered = {_bill_of(i, ids) for s in sentences for i in CITE.findall(s)}
    missed = [(k, v) for k, v in facts.items() if _bill_of(k, ids) not in covered]
    if not missed:
        return ""
    items = [f"{v.get('bill', k)} {v.get('section', '')}".strip() + f" [cite:{k}]" for k, v in missed]
    return "Also matched, not covered above: " + "; ".join(items) + "."


def about_arbitration(question: str, route: dict) -> bool:
    text = " ".join([question, route.get("subject", ""), *route.get("keywords", [])])
    return bool(arb.ADR.search(text) or arb.TITLE9.search(text))


def bills_named(sentence: str, bills: dict[str, str]) -> set[str]:
    """Bill ids whose label ("H.R. 4640") appears in the sentence, outside [cite:...] tags."""
    text = CITE.sub(" ", sentence)
    return {bid for label, bid in bills.items()
            if re.search(r"(?<![\w.])" + r"\s*".join(map(re.escape, label.split())) + r"(?!\d)", text)}


def verify(sentences: list[str], valid_ids: set[str], bills: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Keep sentences whose every [cite:...] names a known fact (and that have at least one), and
    that cite every bill they name. `bills` maps bill label -> bill id."""
    keep, drop = [], []
    for s in sentences:
        ids = CITE.findall(s)
        ok = bool(ids) and all(i in valid_ids for i in ids)
        if ok and bills:
            ok = all(any(i == b or i.startswith(b + "/") for i in ids) for b in bills_named(s, bills))
        (keep if ok else drop).append(s.strip())
    return keep, drop


def _bill_ids(labels: list[str], ctx) -> list[str]:
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    by = {norm(b["bill"]): b["id"] for b in ctx.bills}
    return [by[norm(l)] for l in labels if norm(l) in by]


def _lookup(ans: Answer, ctx, search, codes, concepts, terms: pd.DataFrame, enacted_only: bool) -> None:
    info = {str(t.term): t for t in terms.itertuples(index=False)}
    df = Q.lookup(ctx.graph, search, topics=codes, concepts=concepts, impact_terms=list(info))
    if enacted_only and not df.empty:
        enacted = {str(ctx.graph.value(iri(b), RDFS.label)) for b in df.billId.unique()
                   if "Became Public Law" in str(ctx.graph.value(iri(b), NAV.latestAction) or "")}
        df = df[df.billLabel.isin(enacted)]
        ans.notes.append("Status: enacted only.")
    ans.table = df
    titles = code_titles(ctx.graph)
    topic_rows = df[df.matchedBy == "topic"] if not df.empty else df
    for pid, grp in (topic_rows.groupby("provId", sort=False) if not topic_rows.empty else []):
        r = grp.iloc[0]
        labs = "; ".join(
            f"{str(c).rsplit('/', 1)[1]} {titles.get(str(c).rsplit('/', 1)[1], '')} "
            f"({'pending review' if s == 'pending_review' else 'accepted'}, {conf} confidence)"
            for c, s, conf in grp[["code", "status", "confidence"]].drop_duplicates().itertuples(index=False))
        quote = r.quote if len(r.quote) < 400 else r.quote[:400] + "…"
        ans.citations[pid] = {"fact": f"{r.billLabel} {r.section} ({r.heading}) is labeled {labs}. Text: \"{quote}\"",
                              "bill": r.billLabel, "section": r.section, "url": r.url, "quote": r.quote,
                              "start": int(r.start), "end": int(r.end), "on_boundary": bool(r.onBoundary)}
        if bool(r.onBoundary):
            ans.readings[pid] = _readings(ctx, pid)
    _impact_facts(ans, ctx, df[df.matchedBy == "impact"] if not df.empty else df, info)
    concept_rows = df[df.matchedBy == "concept"] if not df.empty else df
    if topic_rows.empty and not ans.citations and not concept_rows.empty:  # only vocabulary matches
        for pid, grp in concept_rows.groupby("provId", sort=False):
            r = grp.iloc[0]
            ans.citations[pid] = {"fact": f"{r.billLabel} {r.section} ({r.heading}) mentions \"{r.quote}\".",
                                  "bill": r.billLabel, "section": r.section, "url": r.url, "quote": r.quote,
                                  "start": int(r.start), "end": int(r.end), "on_boundary": bool(r.onBoundary)}


def _impact_facts(ans: Answer, ctx, rows: pd.DataFrame, info: dict) -> None:
    """One fact per provision naming its arbitration impact wording (High impact first)."""
    if rows.empty:
        return
    rank = {"High": 0, "Medium": 1}
    rows = rows.assign(_rank=[rank.get(str(info[str(c)].impact), 2) for c in rows.concept]).sort_values(["_rank", "start"])
    for pid, grp in rows.groupby("provId", sort=False):
        r, used = grp.iloc[0], []
        for c, quote in grp[["concept", "quote"]].itertuples(index=False):
            t = info[str(c)]
            if all(u[0] != t.label for u in used):
                used.append((t.label, f'"{quote}" ({t.group}, {t.impact} impact: {t.why})'))
        wording = "; ".join(u[1] for u in used[:3])
        if pid in ans.citations:  # already cited for a topic: add the wording to that fact
            ans.citations[pid]["fact"] += f" Arbitration impact wording: {wording}."
            continue
        ans.citations[pid] = {"fact": f"{r.billLabel} {r.section} ({r.heading}) addresses arbitration and uses "
                                      f"arbitration impact wording: {wording}.",
                              "bill": r.billLabel, "section": r.section, "url": r.url, "quote": r.quote,
                              "start": int(r.start), "end": int(r.end), "on_boundary": bool(r.onBoundary)}
        if bool(r.onBoundary):
            ans.readings[pid] = _readings(ctx, pid)


def _readings(ctx, prov_id: str) -> list[dict]:
    g, out = ctx.graph, []
    for r in g.objects(iri(prov_id), NAV.hasReading):
        out.append({"id": str(r).split("/id/", 1)[1], "label": str(g.value(r, NAV.readingLabel)),
                    "text": str(g.value(r, NAV.readingText)), "note": "placeholder - not TORF"})
    return sorted(out, key=lambda r: r["label"])


def _comparison(ans: Answer, ctx, bill_ids, codes) -> None:
    df = Q.comparison(ctx.graph, bill_ids)
    ans.table = df
    titles = code_titles(ctx.graph)
    for bid, grp in df.groupby("billId", sort=False):
        topics = sorted({str(v).rsplit("/", 1)[1] for v in grp[grp.kind == "topic"].value})
        forces = grp[grp.kind == "deontic"].value.value_counts().to_dict()
        head = grp.headline.dropna()
        h = str(head.iloc[0]).rsplit("/", 1)[1] if not head.empty else "none"
        ans.citations[bid] = {"fact": f"{grp.billLabel.iloc[0]} ({grp.title.iloc[0]}): final topic {h} "
                                      f"{titles.get(h, '')}; topics {', '.join(topics) or 'none'}; legal-effect cues "
                                      f"{', '.join(f'{k} {v}' for k, v in forces.items()) or 'none'}.",
                              "bill": grp.billLabel.iloc[0]}


def _trend(ans: Answer, ctx, search, sessions, codes) -> None:
    df = Q.trend(ctx.graph, search, sessions, codes)
    ans.table = df
    labels = {b["id"]: b["bill"] for b in ctx.bills}
    for row in df.itertuples(index=False):
        ids = sorted(str(row.billIds).split())
        # Cite the month's first bill; the fact names all of them (each is a citable node too).
        ans.citations[ids[0]] = {"fact": f"{row.month}: {row.bills} bill(s) introduced with these topics "
                                         f"({', '.join(labels.get(i, i) for i in ids)}).",
                                 "bill": labels.get(ids[0], ids[0]), "also": ids[1:]}
