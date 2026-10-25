"""App state and the JSON the frontend reads: load the prebuilt graph once, answer questions,
list and record review decisions.

The graph is built offline (scripts/build_app_graph.py) and only loaded here; the app doesn't
need pyshacl or the bill files. GRAPH_PATH picks the file; by default data/graph.ttl (local,
with AAA code titles) when present, else data/graph.public.ttl.gz (codes only, hosted builds).
Review decisions are applied to the in-memory graph and appended to data/decisions.jsonl
(DECISIONS_PATH), which is replayed at startup.
"""

from __future__ import annotations

import gzip
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml
from rdflib import Graph

from app import llm
from app.synthesis import force_label
from navigator.slice import answer as A
from navigator.slice import queries as Q
from navigator.slice import review
from navigator.slice.matcher import Matcher
from navigator.slice.ontology import NAV, iri
from navigator.sources.urls import deep_link

ROOT = Path(__file__).resolve().parents[1]
FULL_GRAPH = ROOT / "data" / "graph.ttl"
PUBLIC_GRAPH = ROOT / "data" / "graph.public.ttl.gz"
PROFILES = ("gr", "legal", "tl")
BILLS_KEYS = ("official", "textUrl", "urlStatus", "urlChecked", "latest", "latestDate")  # optional fields

BILLS = Q.PREFIXES + """
SELECT ?id ?bill ?title ?jurisdiction ?session ?official ?textUrl ?urlStatus ?urlChecked ?latest ?latestDate
WHERE {
  ?b a nav:Bill ; nav:nodeId ?id ; rdfs:label ?bill ; nav:title ?title ; nav:session ?session ;
     nav:hasJurisdiction ?j .
  ?j nav:jurisdictionCode ?jurisdiction .
  OPTIONAL { ?b nav:officialUrl ?official }
  OPTIONAL { ?b nav:officialTextUrl ?textUrl }
  OPTIONAL { ?b nav:urlStatus ?urlStatus }
  OPTIONAL { ?b nav:urlChecked ?urlChecked }
  OPTIONAL { ?b nav:latestAction ?latest }
  OPTIONAL { ?b nav:latestActionDate ?latestDate }
}
ORDER BY ?id
"""


@dataclass
class AppState:
    graph: Graph
    bills: list[dict]  # what answer.ask needs: bill, id, jurisdiction, session (+ link fields)
    jurisdictions: list[str]
    config: dict
    matcher: Matcher
    codes_only: bool
    graph_file: str
    decisions_path: Path


def _parse(path: Path) -> Graph:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return Graph().parse(data=f.read(), format="turtle")
    return Graph().parse(path, format="turtle")


def graph_path() -> Path:
    if os.environ.get("GRAPH_PATH"):
        return Path(os.environ["GRAPH_PATH"])
    return FULL_GRAPH if FULL_GRAPH.exists() else PUBLIC_GRAPH


def load(path: Path | None = None, decisions: Path | None = None) -> AppState:
    path = path or graph_path()
    g = _parse(path)
    bills = [{k: (None if v is None else str(v)) for k, v in row.asdict().items()} for row in g.query(BILLS)]
    for b in bills:  # unbound OPTIONAL variables are missing from asdict()
        b.update({k: b.get(k) for k in BILLS_KEYS})
    cfg = yaml.safe_load((ROOT / "config" / "slice.yaml").read_text(encoding="utf-8"))
    titles = A.code_titles(g)
    state = AppState(g, bills, sorted({b["jurisdiction"] for b in bills}), cfg,
                     Matcher.from_markdown(ROOT / "data" / "vocabulary.md"), not any(titles.values()),
                     path.name, decisions or Path(os.environ.get("DECISIONS_PATH", ROOT / "data" / "decisions.jsonl")))
    replay(state)
    return state



# Citations -----------------------------------------------------------------------------

def short_jurisdiction(code: str) -> str:
    """"US-CA" -> "CA"; "US-federal" -> "US"."""
    tail = code.split("-", 1)[-1]
    return tail if len(tail) == 2 and tail.isupper() else "US"


def context(text: str, start: int, end: int, pad: int = 140) -> dict | None:
    """The words around a short cited span, for showing the match highlighted in its sentence."""
    if not text or end - start >= len(text) or end <= start:
        return None
    lo, hi = max(0, start - pad), min(len(text), end + pad)
    return {"before": ("…" if lo else "") + text[lo:start], "match": text[start:end],
            "after": text[end:hi] + ("…" if hi < len(text) else "")}


def citation(state: AppState, pid: str, base: dict) -> dict:
    bill = next((b for b in state.bills if b["id"] == base.get("bill_id")), None) or {}
    jur = bill.get("jurisdiction", "")
    quote = base.get("quote", "")
    target = bill.get("textUrl") or bill.get("official")
    return {
        "id": pid, "bill": base.get("bill", ""), "bill_id": base.get("bill_id", ""),
        "section": base.get("section", ""), "heading": base.get("heading", ""),
        "chip": f"{short_jurisdiction(jur)} {base.get('bill', '')} · {base.get('section', '')}".strip(" ·"),
        "jurisdiction": jur, "jurisdiction_label": state.config["jurisdictions"].get(jur, {}).get("label", jur),
        "status": bill.get("latest") or "", "status_date": bill.get("latestDate") or "",
        "quote": quote, "start": base.get("start", 0), "end": base.get("end", 0),
        "official_url": bill.get("official"), "deep_link": deep_link(target, quote) if bill.get("official") else None,
        "url_status": bill.get("urlStatus"), "url_checked": bill.get("urlChecked"),
        "on_boundary": bool(base.get("on_boundary")), "source_url": base.get("url", ""),
        "context": context(str(state.graph.value(iri(pid), NAV.text) or ""), base.get("start", 0), base.get("end", 0)),
    }


def _reading_extras(state: AppState, reading_id: str) -> dict:
    node = iri(reading_id)
    span = state.graph.value(node, NAV.sourceSpan)
    return {"anchor": str(state.graph.value(span, NAV.quote) or "") if span is not None else "",
            "method": str(state.graph.value(node, NAV.method) or "")}


# Ask -------------------------------------------------------------------------------------

def ask(state: AppState, question: str, profile: str = "legal", overrides: dict | None = None) -> dict:
    profile = profile if profile in PROFILES else "legal"
    ans = A.ask(question, state, llm.get_provider(state, profile), overrides)
    titles = A.code_titles(state.graph)
    cites = {pid: citation(state, pid, v) for pid, v in {**ans.cell_citations, **ans.citations}.items()}
    labels = {pid: [{**l, "title": titles.get(l["code"], "")} for l in v.get("labels", [])]
              for pid, v in ans.citations.items()}
    sentences = [{"text": A.CITE.sub("", s).replace(" .", ".").strip(), "cites": A.CITE.findall(s)}
                 for s in ans.sentences]
    bills = {v["bill_id"] for v in ans.citations.values() if v.get("bill_id")}
    readings = {pid: [{**r, **_reading_extras(state, r["id"])} for r in rs] for pid, rs in ans.readings.items()}
    for row in ans.grid:
        for cell in row["cells"]["legal_effect"]:
            cell["value"] = f"{force_label(cell['force'])} ({cell['count']})"
    return {
        "question": question, "profile": profile, "provider": llm.provider_name(),
        "type": ans.route.get("type", "lookup"), "route": ans.route, "notes": ans.notes, "follow_up": ans.follow_up,
        "defaults": {**ans.defaults, "jurisdictions": [state.config["jurisdictions"].get(j, {}).get("label", j)
                                                       for j in ans.jurisdictions_searched]},
        "summary": {"provisions": len(ans.citations), "bills": len(bills)} if ans.citations else None,
        "sentences": sentences, "rejected": ans.rejected, "citations": cites, "labels": labels,
        "readings": readings, "grid": ans.grid, "codes_only": state.codes_only,
    }


# Review ----------------------------------------------------------------------------------

def review_items(state: AppState) -> list[dict]:
    out = []
    for it in review.pending(state.graph):
        if not it["readings"]:
            continue  # this queue is for competing readings
        readings = [{**r, **_reading_extras(state, r["id"]), "note": "placeholder - not TORF"} for r in it["readings"]]
        base = {"bill": it["bill_label"], "bill_id": it["bill_id"], "section": it["section"],
                "heading": it["heading"], "quote": it["text"][:300], "start": 0, "end": min(300, len(it["text"]))}
        out.append({"id": it["provision"], "citation": citation(state, it["provision"], base),
                    "heading": it["heading"], "text": it["text"], "reasons": it["reasons"], "readings": readings,
                    "pending_topics": it["pending_topics"]})
    return out


def decide(state: AppState, provision: str, choice: str, rationale: str, cited: list[str], reviewer: str = "") -> dict:
    """choice: "A" | "B" | "ambiguous". Applies it to the graph and appends it to decisions.jsonl."""
    if provision not in {i["id"] for i in review_items(state)}:
        raise KeyError(provision)
    valid = {str(p) for p in state.graph.objects(None, NAV.nodeId)}
    if bad := [c for c in cited if c not in valid]:
        raise ValueError(f"unknown cited sections: {', '.join(bad)}")
    rec = {"provision": provision, "choice": choice, "rationale": rationale, "cited": cited,
           "reviewer": reviewer, "at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
    node = _apply(state, rec)
    state.decisions_path.parent.mkdir(parents=True, exist_ok=True)
    with state.decisions_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return {"id": node, **rec}


def _apply(state: AppState, rec: dict) -> str:
    choice = rec["choice"]
    if choice not in ("A", "B", "ambiguous"):
        raise ValueError("choice must be A, B, or ambiguous")
    return review.decide(state.graph, None, rec["provision"], "ambiguous" if choice == "ambiguous" else "chosen",
                         rec["rationale"], rec.get("reviewer", ""), reading=None if choice == "ambiguous" else choice,
                         cited=rec.get("cited", []), at=rec.get("at"))


def replay(state: AppState) -> int:
    if not state.decisions_path.exists():
        return 0
    n = 0
    for line in state.decisions_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            _apply(state, json.loads(line))
            n += 1
    return n
