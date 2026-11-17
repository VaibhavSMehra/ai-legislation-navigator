"""App state and the JSON the UI and API read: load the prebuilt graph once, answer questions,
list and record review decisions.

The graph is built offline (scripts/build_app_graph.py) and only loaded here; the app doesn't
need pyshacl or the bill files. GRAPH_PATH picks the file; by default data/graph.ttl (local,
with AAA code titles) when present, else data/graph.public.ttl.gz (codes only, hosted builds).
Review decisions are applied to the in-memory graph and appended to data/decisions.jsonl
(DECISIONS_PATH), which is replayed at startup.

TORF (navigator.torf): when data/torf/results.json and config/torf_constants.yaml exist (both
local only), their results are added to the in-memory graph at load and each answer carries a
tonal view per cited provision; surfaced interpretation sets join the review queue. Hosted builds
have neither file, so they show no tonal scores.

Pitches (navigator.slice.pitch): one-line, model-written descriptions of each bill from
data/processed/pitches.json (local, written by scripts/backfill_pitches.py), loaded when present.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml
from rdflib import RDF, RDFS, Graph

from app import llm
from app.synthesis import force_label
from navigator.slice import answer as A
from navigator.slice import focus as F
from navigator.slice import labels as L
from navigator.slice import pitch as P
from navigator.slice import queries as Q
from navigator.slice import review
from navigator.slice.matcher import Matcher
from navigator.slice.ontology import NAV, iri
from navigator.slice.semantic import Semantic
from navigator.sources.urls import deep_link
from navigator.torf import overlay as torf

ROOT = Path(__file__).resolve().parents[1]
FULL_GRAPH = ROOT / "data" / "graph.ttl"
PUBLIC_GRAPH = ROOT / "data" / "graph.public.ttl.gz"
PROFILES = ("gr", "legal", "tl")
log = logging.getLogger(__name__)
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
    semantic: Semantic | None = None  # local embeddings + BM25 (None when the index isn't built)
    torf: dict | None = None  # TORF results by provision (None: TORF off or not built)
    focus: F.Focus | None = None  # stemmed words per section, for "none of the loaded bills mentions ..."
    pitches: dict | None = None  # bill id -> {pitch, provisions} (None: not built)


def _parse(path: Path) -> Graph:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return Graph().parse(data=f.read(), format="turtle")
    return Graph().parse(path, format="turtle")


def state_bill_labels(g: Graph) -> list[tuple]:
    """State bills carry the state's own number ("SB894"), which doesn't say whose bill it is: shown
    as "CA SB 894", so every answer, card and citation names the state. Federal labels stay."""
    from rdflib import Literal
    out = []
    for b in g.subjects(RDF.type, NAV.Bill):
        code = str(g.value(g.value(b, NAV.hasJurisdiction), NAV.jurisdictionCode) or "")
        old = g.value(b, RDFS.label)
        if not code or code == "US-federal" or old is None:
            continue
        abbr = short_jurisdiction(code)
        new = re.sub(r"^([A-Za-z.]+)\s*(\d)", r"\1 \2", str(old))
        if not new.startswith(abbr + " "):
            out.append((b, old, Literal(f"{abbr} {new}")))
    return out


def graph_path() -> Path:
    if os.environ.get("GRAPH_PATH"):
        return Path(os.environ["GRAPH_PATH"])
    return FULL_GRAPH if FULL_GRAPH.exists() else PUBLIC_GRAPH


def load(path: Path | None = None, decisions: Path | None = None) -> AppState:
    path = path or graph_path()
    g = _parse(path)
    from navigator.slice import queries as Q
    Q.use_store(g, path)  # lookup, comparison, trend and impact queries run on a pyoxigraph copy
    Q.relabel(g, state_bill_labels(g))
    bills = [{k: (None if v is None else str(v)) for k, v in row.asdict().items()} for row in g.query(BILLS)]
    for b in bills:  # unbound OPTIONAL variables are missing from asdict()
        b.update({k: b.get(k) for k in BILLS_KEYS})
    cfg = yaml.safe_load((ROOT / "config" / "slice.yaml").read_text(encoding="utf-8"))
    titles = A.code_titles(g)
    state = AppState(g, bills, sorted({b["jurisdiction"] for b in bills}), cfg,
                     Matcher.from_markdown(ROOT / "data" / "vocabulary.md"), not any(titles.values()),
                     path.name, decisions or Path(os.environ.get("DECISIONS_PATH", ROOT / "data" / "decisions.jsonl")))
    state.focus = F.Focus.build({str(g.value(p, NAV.nodeId)): str(g.value(p, NAV.text) or "")
                                 for p in g.subjects(RDF.type, NAV.Provision)})
    state.torf = torf.load(g)
    if state.torf:
        log.info("TORF: %d provisions scored (constants %s, preliminary)", len(state.torf["provisions"]),
                 state.torf["run"]["constants_version"])
    state.pitches = P.load(Path(os.environ.get("PITCHES_PATH", P.PATH))) or None
    if state.pitches:
        log.info("pitches: %d bills", len(state.pitches))
    replay(state)
    if os.environ.get("SEMANTIC", "").lower() != "off":
        texts = {str(g.value(p, NAV.nodeId)): str(g.value(p, NAV.text) or "") for p in g.subjects(RDF.type, NAV.Provision)}
        state.semantic = Semantic.load(texts)
        if state.semantic is None:
            log.warning("semantic index missing or stale: run scripts/build_semantic_index.py (keyword search only)")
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
        "topic": base.get("topic", ""),  # the topic whose search found it (text matches)
        "context": context(str(state.graph.value(iri(pid), NAV.text) or ""), base.get("start", 0), base.get("end", 0)),
    }


def _reading_extras(state: AppState, reading_id: str) -> dict:
    node = iri(reading_id)
    span = state.graph.value(node, NAV.sourceSpan)
    return {"anchor": str(state.graph.value(span, NAV.quote) or "") if span is not None else "",
            "method": str(state.graph.value(node, NAV.method) or "")}


# Ask -------------------------------------------------------------------------------------

def starters() -> list[dict]:
    """{label, message, icon} for each starter question (config/suggestions.yaml)."""
    return yaml.safe_load((ROOT / "config" / "suggestions.yaml").read_text(encoding="utf-8"))


def roles() -> dict:
    """{id: {label, description, angle}} in toggle order (config/roles.yaml)."""
    return (yaml.safe_load((ROOT / "config" / "roles.yaml").read_text(encoding="utf-8")) or {}).get("roles") or {}


def ui_text() -> dict:
    """Editable screen wording (config/ui_text.yaml), e.g. the color-scale tooltip."""
    return yaml.safe_load((ROOT / "config" / "ui_text.yaml").read_text(encoding="utf-8")) or {}


def suggestions() -> list[str]:
    return [s["message"] for s in starters()]


def counts(state: AppState) -> dict:
    """Headline numbers for the landing view."""
    g = state.graph
    return {"bills": len(state.bills), "provisions": sum(1 for _ in g.subjects(RDF.type, NAV.Provision)),
            "topics": len({str(o) for o in g.objects(None, NAV.topic)})}


def ask(state: AppState, question: str, profile: str = "legal", overrides: dict | None = None,
        progress=None, history: list[dict] | None = None, role: str | None = None) -> dict:
    """`history`: the conversation's earlier turns, oldest first, as each answer's "turn" returned
    them (used in CHAT_MODE=conversational; the rules ignore it)."""
    import time
    profile = profile if profile in PROFILES else "legal"
    templates = llm.RuleProvider(state, profile)
    marks = [("start", time.perf_counter())]

    def stage(name):  # time each stage, so a slow answer's log says where the time went
        marks.append((name, time.perf_counter()))
        if progress:
            progress(name)

    role = role if role in roles() else None
    ans = A.ask(question, state, llm.get_provider(state, profile, history, role), overrides,
                fallback=lambda facts: templates.narrate(question, facts), progress=stage)
    marks.append(("answer", time.perf_counter()))
    out = {**answer_json(state, ans, question, profile), "role": role}
    marks.append(("json", time.perf_counter()))
    log.info("ask stages: %s (%d facts); steps: %s", ", ".join(f"{n} {t - p:.1f}s" for (_, p), (n, t) in zip(marks, marks[1:])),
             len(ans.citations), ", ".join(f"{n} {s}s" for n, s in ans.timings))
    return out


def turn(state: AppState, r: dict) -> dict:
    """What the next question may refer back to: the question, its plan, and the bills it cited in
    the order the answer brings them up ("the second one")."""
    labels = {b["id"]: b["bill"] for b in state.bills}
    cites = r["citations"]
    order = [c for s in r["sentences"] for c in s["cites"]] + list(cites)
    bills = list(dict.fromkeys(cites[c]["bill_id"] for c in order if c in cites and cites[c].get("bill_id")))
    if r["route"].get("bill_id"):
        bills = [r["route"]["bill_id"]] + [b for b in bills if b != r["route"]["bill_id"]]
    route = r["route"]
    plan = route.get("plan") or {"intent": route.get("type"), "topics": [route["subject_shown"]] if route.get("subject_shown") else [],
                                 "jurisdictions": route.get("jurisdictions", []), "status": route.get("status", "any")}
    return {"question": r["question"], "plan": plan, "bills": [labels.get(b, b) for b in bills[:10]]}


def summarize(state: AppState, topic: str = "", bill_ids: list[str] | None = None, profile: str = "legal") -> dict:
    """A cited summary of a topic or of named bills (see answer.summarize); same JSON as ask()."""
    profile = profile if profile in PROFILES else "legal"
    templates = llm.RuleProvider(state, profile)
    ans = A.summarize(state, llm.get_provider(state, profile), topic=topic, bill_ids=bill_ids or [],
                      fallback=lambda facts: templates.narrate("", facts))
    log.info("summarize %s: %d facts, %d sentences kept, %d rejected, narration=%s",
             topic or bill_ids, len(ans.citations), len(ans.sentences), len(ans.rejected), ans.narration)
    return answer_json(state, ans, ans.question, profile)


def answer_json(state: AppState, ans: A.Answer, question: str, profile: str) -> dict:
    titles = A.code_titles(state.graph)
    cites = {pid: citation(state, pid, v) for pid, v in {**ans.cell_citations, **ans.citations}.items()}
    labels = {pid: [{**l, "title": titles.get(l["code"], ""), "label": L.label(l["code"])} for l in v.get("labels", [])]
              for pid, v in ans.citations.items()}
    sentences = [{"text": A.CITE.sub("", s).replace(" .", ".").strip(), "cites": A.CITE.findall(s)}
                 for s in ans.sentences]
    bills = {v["bill_id"] for v in ans.citations.values() if v.get("bill_id")}
    readings = {pid: [{**r, **_reading_extras(state, r["id"])} for r in rs] for pid, rs in ans.readings.items()}
    for row in ans.grid:
        for cell in row["cells"]["legal_effect"]:
            cell["value"] = f"{force_label(cell['force'])} ({cell['count']})"
    return {
        "question": question, "profile": profile, "provider": llm.provider_name(), "narration": ans.narration,
        "type": ans.route.get("type", "lookup"), "route": ans.route, "notes": ans.notes, "follow_up": ans.follow_up,
        "findings": ans.findings,
        "defaults": {**ans.defaults, "jurisdictions": [state.config["jurisdictions"].get(j, {}).get("label", j)
                                                       for j in ans.jurisdictions_searched]},
        "summary": {"provisions": len(ans.citations), "bills": len(bills)} if ans.citations else None,
        "sentences": sentences, "rejected": ans.rejected, "citations": cites, "labels": labels,
        "readings": readings, "grid": ans.grid, "codes_only": state.codes_only, "chat_mode": llm.chat_mode(),
        "choices": [{"code": c, "label": "Overall federal landscape" if c == "*" else L.label(c)} for c in ans.choices],
        "landscape": ans.landscape, "places": ans.places,
        "torf": tonal(state, list(cites)),
    }


def tonal(state: AppState, pids: list[str]) -> dict:
    """TORF view per provision ({} when TORF is off or not built)."""
    if not state.torf:
        return {}
    out = {}
    for pid in pids:
        v = torf.view(state.torf, pid, str(state.graph.value(iri(pid), NAV.text) or ""))
        if v:
            out[pid] = v
    return out


def slim(r: dict) -> dict:
    """The public /ask and /summarize shape: {answer, citations, slots}. `answer` holds the cited
    sentences (cite tags removed; each lists its citation IDs); `slots` is what the router read from
    the question plus the defaults it applied."""
    order = list(dict.fromkeys(c for s in r["sentences"] for c in s["cites"]))
    keys = ("type", "subject", "codes", "keywords", "jurisdictions", "bills", "status", "window", "missing", "unknown")
    return {
        "answer": {"text": " ".join(s["text"] for s in r["sentences"]), "sentences": r["sentences"],
                   "findings": r.get("findings", []), "notes": r["notes"], "follow_up": r["follow_up"],
                   "narration": r["narration"]},
        "citations": [r["citations"][c] for c in order if c in r["citations"]],
        "slots": {**{k: r["route"][k] for k in keys if k in r["route"]}, "defaults": r["defaults"],
                  "provider": r["provider"]},
    }


# Bills -----------------------------------------------------------------------------------

def _natural(s: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def bill_detail(state: AppState, bill_id: str) -> dict | None:
    """One bill: metadata, official links, and its AI provisions (public bill text, topic codes)."""
    bill = next((b for b in state.bills if b["id"] == bill_id), None)
    if bill is None:
        return None
    g, node = state.graph, iri(bill_id)
    provisions = []
    for p in g.objects(node, NAV.hasProvision):
        topics = sorted({(str(g.value(a, NAV.topic)).rsplit("/", 1)[1], str(g.value(a, NAV.status)))
                         for a in g.objects(p, NAV.assignment)})
        boundary = g.value(p, NAV.onBoundary)
        provisions.append({"id": str(g.value(p, NAV.nodeId)), "section": str(g.value(p, NAV.sectionLabel)),
                           "heading": str(g.value(p, NAV.heading) or ""), "text": str(g.value(p, NAV.text) or ""),
                           "topics": [{"code": c, "status": st} for c, st in topics if st != "rejected"],
                           "on_boundary": bool(boundary.toPython()) if boundary is not None else False})
    provisions.sort(key=lambda x: _natural(x["section"]))
    headline = g.value(node, NAV.headlineTopic)
    return {"id": bill_id, "bill": bill["bill"], "title": bill["title"], "jurisdiction": bill["jurisdiction"],
            "session": bill["session"], "final_topic": str(headline).rsplit("/", 1)[1] if headline is not None else None,
            "latest_action": bill.get("latest"), "latest_action_date": bill.get("latestDate"),
            "official_url": bill.get("official"), "official_text_url": bill.get("textUrl"),
            "url_status": bill.get("urlStatus"), "url_checked": bill.get("urlChecked"),
            "source_url": str(g.value(node, NAV.sourceURL) or ""), "provisions": provisions}


# Health ----------------------------------------------------------------------------------

def health(state: AppState | None) -> tuple[bool, dict]:
    """(healthy, report). Healthy means the graph is loaded and, if LLM_PROVIDER=ollama, Ollama
    answers with the configured model pulled. With provider "none" Ollama is reported, not required."""
    import urllib.request  # stdlib: the Docker image doesn't install requests
    provider = llm.provider_name()
    graph = {"ok": state is not None and len(state.graph) > 0, "file": state.graph_file if state else None,
             "triples": len(state.graph) if state else 0, "bills": len(state.bills) if state else 0}
    cfg = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))["ollama"]
    ollama = {"required": provider == "ollama", "url": cfg["base_url"], "model": cfg["model"]}
    try:
        # Ollama listens on 127.0.0.1; on Windows "localhost" tries ::1 first and stalls ~2 s.
        url = cfg["base_url"].rstrip("/").replace("//localhost", "//127.0.0.1") + "/api/tags"
        with urllib.request.urlopen(url, timeout=2) as resp:
            tags = json.loads(resp.read()).get("models", [])
        ollama.update(reachable=True, ok=any(m.get("name") == cfg["model"] for m in tags))
        if not ollama["ok"]:
            ollama["error"] = f"model {cfg['model']} is not pulled"
    except (OSError, ValueError) as exc:  # URLError and timeouts are OSErrors
        ollama.update(reachable=False, ok=False, error=type(exc).__name__)
    healthy = graph["ok"] and (ollama["ok"] or not ollama["required"])
    return healthy, {"status": "ok" if healthy else "degraded", "provider": provider, "graph": graph,
                     "ollama": ollama, "request_timeout_seconds": request_timeout()}


def request_timeout() -> int:
    """How long a client should wait for /ask or /summarize: seconds with rules and templates; with
    the local model, two calls (route + narrate) plus loading it into memory, ~1 minute measured."""
    if os.environ.get("REQUEST_TIMEOUT_SECONDS"):
        return int(os.environ["REQUEST_TIMEOUT_SECONDS"])
    return 300 if llm.provider_name() == "ollama" else 60


# Review ----------------------------------------------------------------------------------

def review_items(state: AppState, only: str | None = None) -> list[dict]:
    """Competing readings waiting for a person: hand-written candidate readings, and every TORF
    interpretation set whose divergence is material (it may not be auto-selected). `only`: just
    the items of that one provision (much faster than building the whole queue)."""
    out = []
    for it in review.pending(state.graph):
        if not it["readings"] or (only and it["provision"] != only):
            continue  # this queue is for competing readings
        readings = [{**r, **_reading_extras(state, r["id"]), "note": "placeholder - not TORF"} for r in it["readings"]]
        base = {"bill": it["bill_label"], "bill_id": it["bill_id"], "section": it["section"],
                "heading": it["heading"], "quote": it["text"][:300], "start": 0, "end": min(300, len(it["text"]))}
        out.append({"id": it["provision"], "kind": "placeholder", "citation": citation(state, it["provision"], base),
                    "heading": it["heading"], "text": it["text"], "reasons": it["reasons"], "readings": readings,
                    "pending_topics": it["pending_topics"]})
    if state.torf:
        out += torf_review_items(state, [only] if only else None)
    return out


def review_item(state: AppState, item_id: str) -> dict | None:
    """One open review item by its id (a provision id, or "<provision>#torf/s<k>"), or None."""
    return next((i for i in review_items(state, only=item_id.split("#", 1)[0]) if i["id"] == item_id), None)


def torf_review_items(state: AppState, pids: list[str] | None = None) -> list[dict]:
    done = review.decided_items(state.graph)
    out = []
    for pid in sorted(state.torf["provisions"] if pids is None else [p for p in pids if p in state.torf["provisions"]]):
        text = state.graph.value(iri(pid), NAV.text)
        if text is None:  # TORF results can outlive a provision the graph no longer has
            continue
        v = torf.view(state.torf, pid, str(text))
        for st in (v["sets"] if v else []):
            if not st["surfaced"] or (pid, st["id"].split("#", 1)[1]) in done:
                continue
            m = A._prov_meta(state, pid)
            start = max(text.find(st["text"]), 0)
            base = {**m, "quote": st["text"], "start": start, "end": start + len(st["text"])}
            why = [f"TORF: the readings differ in legal force (D {st['D']:.2f}"
                   + (", on opposite sides of the generative/restrictive divide" if st["M"] else "")
                   + (f", reaching {st['R']} later sentence{'s' if st['R'] != 1 else ''}" if st["R"] else "") + ")",
                   "Ambiguity: " + "; ".join(st["sources"])]
            out.append({"id": st["id"], "kind": "torf", "citation": citation(state, pid, base),
                        "heading": m["heading"], "text": text, "sentence": st["text"], "about": st["about"],
                        "reasons": why, "pending_topics": [],
                        "readings": [{**r, "id": f"{pid}/torf/s{st['sentence']}/{r['label']}", "anchor": "",
                                      "method": "TORF"} for r in st["readings"]]})
    return out


def decide(state: AppState, provision: str, choice: str, rationale: str, cited: list[str], reviewer: str = "") -> dict:
    """choice: "A" | "B" | "ambiguous" for candidate readings; a TORF reading label ("I1", ...) or
    "ambiguous" (irreducible) for a TORF set, whose id is "<provision>#torf/s<k>". Applies it to the
    graph and appends it to decisions.jsonl."""
    item = review_item(state, provision)
    if item is None:
        raise KeyError(provision)
    labels = {r["label"] for r in item["readings"]}
    if item["kind"] == "torf" and choice != "ambiguous" and choice not in labels:
        raise ValueError(f"choose one of {', '.join(sorted(labels))} or ambiguous")
    valid = {str(p) for p in state.graph.objects(None, NAV.nodeId)}
    if bad := [c for c in cited if c not in valid]:
        raise ValueError(f"unknown cited sections: {', '.join(bad)}")
    rec = {"provision": provision, "choice": choice, "rationale": rationale, "cited": cited,
           "reviewer": reviewer, "at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
    node = _apply(state, rec)
    state.decisions_path.parent.mkdir(parents=True, exist_ok=True)
    with state.decisions_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    for k in ("_bills_index", "_changes"):  # the screens' cached lists count open flags (app/screens.py)
        state.__dict__.pop(k, None)
    return {"id": node, **rec}


def _apply(state: AppState, rec: dict) -> str:
    choice = rec["choice"]
    pid, _, item = rec["provision"].partition("#")  # "<provision>#torf/s3" for a TORF set
    if not item and choice not in ("A", "B", "ambiguous"):
        raise ValueError("choice must be A, B, or ambiguous")
    if item and not (choice == "ambiguous" or re.fullmatch(r"I\d+", choice)):
        raise ValueError("choice must be a TORF reading label (I1, I2, ...) or ambiguous")
    reading = None if choice == "ambiguous" else (f"{item}/{choice}" if item else choice)
    return review.decide(state.graph, None, pid, "ambiguous" if choice == "ambiguous" else "chosen",
                         rec["rationale"], rec.get("reviewer", ""), reading=reading,
                         cited=rec.get("cited", []), at=rec.get("at"), item=item or "readings")


def replay(state: AppState) -> int:
    if not state.decisions_path.exists():
        return 0
    n = 0
    for line in state.decisions_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            _apply(state, json.loads(line))
            n += 1
    return n
