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
- Sections are also found by hybrid text retrieval (semantic.py) when its index is built, so a
  subject with no topic label or vocabulary term ("hiring") still finds the sections about it.
- "landscape" answers count the matching provisions by topic, status, chamber and month
  (landscape.py) and narrate the counts, each sentence cited to example provisions.
- A jurisdiction that isn't loaded never ends in an empty answer: the closest loaded (federal)
  bills are shown, with a finding saying the requested ones aren't loaded.
- Findings (ans.findings) state what the loaded text does NOT contain, before the cited answer:
  distinctive words of the question that no section uses ("patentability"), a requirement no
  section meets ("arbitrators to disclose the exact model and prompt": the closest section is
  moved first), and whether any matching bill is law when the question asks about law. They
  are computed from the text (focus.py) and the bills' latest actions, never written by a model.
- Lookup results are ranked by how many of the question's key terms a section contains, then
  by retrieval similarity; a broad topic match (codes from semantic matching) keeps only the
  sections that use a key term or pass the retrieval threshold.
- Conversational plans (app/planner.py) add: several topics, each searched on its own and merged
  (route["topic_routes"]); a status filter on the bills' latest actions (route["status_wanted"]:
  law, pending, vetoed; status.py), stated in a finding; and for "now" questions a finding that
  splits the cited bills into in force and pending, with effective dates the actions state.
- Place comparisons ("Compare California and Texas AI laws") give a side-by-side table, one column
  per place: the bills on the subject, the ones in force (law), pending, and vetoed or failed (by
  status.py, from each bill's latest action), its sections' legal effect (restrictive / enabling /
  both, landscape.split_effect), the main topics and the closest match; every cell
  is cited, and the bills in force are named in the narrated facts.
- "companions" answers pair House and Senate versions of the same bill (near-identical text,
  nav:companionOf) and compare sponsors, committees, status and their AI sections, counting
  each pair as one policy development.
"""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import yaml
from rdflib import RDF, RDFS, SKOS

from navigator.slice import arbitration as arb
from navigator.slice import bills as B
from navigator.slice import focus as F
from navigator.slice import labels as L
from navigator.slice import landscape as LS
from navigator.slice import queries as Q
from navigator.slice import status as ST
from navigator.slice.ontology import AAA, NAV, iri

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
CITE = re.compile(r"\[cite:([^\]\s]+)\]")
REQUEST_TYPES = ["lookup", "comparison", "trend", "landscape", "bill", "companions", "recent"]
MAX_RECENT = 10  # bills described one by one in a "recent" answer; the rest are counted
MAX_TEXT_HITS = 8  # retrieved sections added to a lookup or landscape
BROAD_KEEP = 8  # a broad topic match keeps at least this many sections
LAW_WORDS = re.compile(r"\b(laws?|statutes?|currently apply|apply to me|in effect|existing law|current law|"
                       r"enacted|proposed legislation)\b", re.I)
NON_LEGISLATIVE = re.compile(r"\b(guidance|regulations?|executive orders?|agency rules?|non-legislative)\b", re.I)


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
    grid: list[dict] = field(default_factory=list)  # comparison: one row per bill, every cell cited
    cell_citations: dict[str, dict] = field(default_factory=dict)  # provisions cited only in grid cells
    defaults: dict = field(default_factory=dict)  # stated defaults the caller can toggle
    narration: str = ""  # "provider", or "fallback" when the provider's sentences were all unusable
    choices: list[str] = field(default_factory=list)  # topic codes offered with a follow-up ("*" = everything)
    landscape: dict | None = None  # chart data for a landscape answer
    findings: list[str] = field(default_factory=list)  # what the loaded text doesn't contain (shown first)
    places: dict | None = None  # place comparison: the side-by-side table, every cell cited
    timings: list = field(default_factory=list)  # (step, seconds) for the log: where a slow answer spent its time

    def tick(self, step: str) -> None:
        import time
        now = time.perf_counter()
        last = getattr(self, "_t", None)
        if last is not None:
            self.timings.append((step, round(now - last, 2)))
        self._t = now


def code_titles(g) -> dict[str, str]:
    """Every AAA code in the graph -> its title ("" in a codes-only public graph)."""
    out = {}
    for cls in (NAV.AAACode, NAV.Cluster, NAV.Topic, NAV.OtherCode, NAV.WatchlistTheme):
        for c in g.subjects(RDF.type, cls):
            code, title = g.value(c, SKOS.notation), g.value(c, SKOS.prefLabel)
            if code:
                out[str(code)] = str(title or "")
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


def _where(ctx, search) -> str:
    """The jurisdictions an answer counts, for its wording: "Colorado", "U.S. federal and Texas";
    "" when it counts everything loaded or more than three places."""
    if set(search) == set(ctx.jurisdictions) or len(search) > 3:
        return ""
    return " and ".join(ctx.config["jurisdictions"].get(j, {}).get("label", j) for j in sorted(search))


def _loaded_label(ctx) -> str:
    labels = [ctx.config["jurisdictions"].get(j, {}).get("label", j) for j in ctx.jurisdictions]
    if len(labels) <= 3:
        return " and ".join(labels)
    states = [j for j in ctx.jurisdictions if j != "US-federal"]  # "federal and 23 states", not a list of 24
    lead = ctx.config["jurisdictions"].get("US-federal", {}).get("label", "federal") + " and " \
        if "US-federal" in ctx.jurisdictions else ""
    return f"{lead}{len(states)} states"


def subject_codes(route: dict, titles: dict[str, str]) -> list[str]:
    """Router codes that exist; if none, codes whose title shares a keyword (deterministic fallback)."""
    codes = [c for c in route.get("codes", []) if c in titles]
    if codes:
        return codes
    words = {w for k in route.get("keywords", []) + [route.get("subject", "")] for w in re.findall(r"[a-z]{5,}", k.lower())}
    return [c for c, t in titles.items() if words & set(re.findall(r"[a-z]{5,}", t.lower())) and len(c) == 3]


def ask(question: str, ctx, tasks, overrides: dict | None = None, fallback=None, progress=None) -> Answer:
    """`overrides` toggles stated defaults: {"status": "any" | "enacted", "labels": "all" | "accepted"}.
    `fallback(facts) -> sentences` writes the answer when narration fails or every sentence is rejected
    (default: the facts themselves, each with its cite). `progress(stage)` is called as work moves
    to "search" and then "narrate" (for a UI's status line)."""
    progress = progress or (lambda stage: None)
    titles = code_titles(ctx.graph)
    route = tasks.route(question, "\n".join(f"{c}: {t}" for c, t in titles.items()), REQUEST_TYPES) or {}
    overrides = overrides or {}
    if overrides.get("status") in ("any", "enacted"):
        route["status"] = overrides["status"]
    labels = overrides.get("labels") if overrides.get("labels") in ("all", "accepted") else "all"
    ans = Answer(question, route)
    ans.defaults = {"status": "enacted" if route.get("status") == "enacted" else "any", "labels": labels}
    if route.get("type") == "out_of_scope":  # conversational plans only: one sentence, no bills
        ans.findings.append(f"That's outside what the Navigator covers: it answers questions about AI legislation "
                            f"in {_loaded_label(ctx)} ({len(ctx.bills)} bills loaded).")
        return ans
    if route.get("advice"):  # "Can we...", "Is it legal to...": conversational plans only
        ans.notes.append("This is legal information drawn from bill text, not legal advice.")
    names = yaml.safe_load((ROOT / "config" / "jurisdiction_names.yaml").read_text(encoding="utf-8"))
    search, missing = resolve_jurisdictions(route.get("jurisdictions", []), ctx.jurisdictions, names)
    ans.jurisdictions_searched = search
    if missing:
        ans.notes.append(f"Only {_loaded_label(ctx)} bills are loaded so far ({len(ctx.bills)} bills); "
                         f"{', '.join(sorted(set(missing)))} bills aren't loaded yet.")
    if not route.get("jurisdictions"):
        ans.notes.append(f"No jurisdiction named: searched everything loaded ({_loaded_label(ctx)}).")
    if missing:
        named = _join_or([_place(m, names) for m in sorted(set(missing))], "and")
        if not search:  # nothing requested is loaded: answer from what is, and say so first
            search = list(ctx.jurisdictions)
            ans.jurisdictions_searched = search
            whose = "state" if named == "State" else named
            ans.findings.append(f"{named} bills aren't loaded yet, so this can't say what {whose} law provides. "
                                f"Below are the closest {_loaded_label(ctx)} bills instead.")
        else:
            ans.findings.append(f"{named} bills aren't loaded yet; this covers {_loaded_label(ctx)} bills only.")
    if not search:
        return ans

    kind = route.get("type", "lookup")
    progress("search")
    if kind == "bill":  # one bill named: its profile (summary, record, every AI section)
        bill_ids = _bill_ids(route.get("bills", []), ctx)
        if not bill_ids:
            ans.follow_up = "Which bill? Name it the way Congress does, for example H.R. 9715 or S. 3193."
            return ans
        progress("narrate")
        _bill_summary(ans, ctx, bill_ids[0], tasks, question)
        return ans
    if kind == "companions":  # House and Senate versions of the same bill
        _companions(ans, ctx, _bill_ids(route.get("bills", []), ctx))
        progress("narrate")
        _narrate(ans, question, ctx, tasks, fallback)
        return ans
    if kind == "recent":  # activity in a time window: introduced, acted on, new versions, changed sections
        _recent(ans, ctx, route, search, include_pending=labels == "all")
        progress("narrate")
        _narrate(ans, question, ctx, tasks, fallback)
        return ans
    if route.get("choices"):  # weak topic match, or "summarize" with no subject: ask, offering choices
        ans.follow_up = route.get("missing") or "Which of these topics do you mean?"
        ans.choices = _choices(ctx, route["choices"])
        return ans
    subs = route.get("topic_routes") or [route]  # several topics: one search each, merged
    codes = list(dict.fromkeys(c for s in subs for c in subject_codes(s, titles)))
    concepts = sorted({m.concept_id for s in subs for k in s.get("keywords", []) for m in ctx.matcher._raw(k)})
    ans.tick("start")
    terms = (Q.impact_terms(ctx.graph, codes, all_terms=about_arbitration(question, route))
             if kind in ("lookup", "landscape") else None)
    ans.tick("impact_terms")
    hit_sets = [(s, _retrieve(ctx, s, search)) for s in subs] if kind in ("lookup", "landscape") else []
    ans.tick("retrieve")
    hits = list({h.provision: h for _, hs in hit_sets for h in hs}.values())
    wanted = route.get("status_wanted") if route.get("status_wanted") in ST.LABEL else None
    keep = (lambda b: ST.bill_status(_latest(ctx, b)) == wanted) if wanted else None
    overall = kind == "landscape" and route.get("overall")
    if (kind in ("lookup", "trend", "landscape") and not overall and not codes and not concepts
            and (terms is None or terms.empty) and not hits):
        ans.follow_up = route.get("missing") or ("Which topic should I look for? For example: deepfakes, hiring, "
                                                 "data privacy, or arbitration.")
        return ans

    if kind == "comparison" and route.get("compare_places") and len(search) >= 2:
        _place_comparison(ans, ctx, search, codes, concepts, route, include_pending=labels == "all")
    elif kind == "comparison":
        bill_ids = _bill_ids(route.get("bills", []), ctx)
        if len(bill_ids) < 2:
            ans.follow_up = "Which bills should I compare? Name at least two (for example, H.R. 6266 and S. 3193)."
            return ans
        _comparison(ans, ctx, bill_ids, codes, include_pending=labels == "all")
        if any((iri(a), NAV.companionOf, iri(b)) in ctx.graph for a in bill_ids for b in bill_ids if a != b):
            ans.findings.append("These are House and Senate versions of the same bill (near-identical text), so "
                                "they are one policy development, not two.")
    elif kind == "trend":
        if not codes:  # trends are counted over topic labels, not vocabulary terms
            ans.follow_up = "Trends are counted by topic code. Which code should I chart? (for example H05)"
            return ans
        sessions = sorted({b["session"] for b in ctx.bills if b["jurisdiction"] in search})
        ans.notes.append(f"Window: month introduced within session(s) {', '.join(sessions)}.")
        _trend(ans, ctx, search, sessions, codes, include_pending=labels == "all")
    elif kind == "landscape":
        _landscape(ans, ctx, search, codes, concepts, terms, hits, bool(overall), include_pending=labels == "all",
                   keep=keep)
    else:
        _lookup(ans, ctx, search, codes, concepts, terms, enacted_only=route.get("status") == "enacted" and not wanted,
                include_pending=labels == "all")
        ans.tick("lookup")
        for s, hs in hit_sets:
            _text_facts(ans, ctx, hs, s)
        ans.tick("text_facts")
        defined = _definitions(ans, ctx, question, search)
        if keep:
            _keep_bills(ans, keep)
        if not defined:
            _focus(ans, ctx, route, question)
        ans.tick("focus")
        if not wanted and not route.get("now"):
            _law_status(ans, ctx, question)
        ans.tick("law_status")
    if wanted and kind in ("lookup", "landscape"):
        _status_finding(ans, ctx, search, wanted)
    if route.get("now") and kind in ("lookup", "landscape"):
        _now_finding(ans, ctx)

    if not ans.citations and not ans.follow_up:  # never an empty answer: say what was searched
        subject = route.get("subject_text") or route.get("subject") or "that"
        ans.notes.append(f"No provision in the {len(ctx.bills)} loaded bills matches {subject}.")
    progress("narrate")
    _narrate(ans, question, ctx, tasks, fallback)
    return ans


ROLE_FACT_CHARS = 300  # per section: enough of the text for the model to frame it for a reader


def _bill_summary(ans: Answer, ctx, bill_id: str, tasks=None, question: str = "") -> None:
    """A bill's plain-language summary (drafted offline by the local model, each sentence citing the
    sections it rests on) and a sentence from its record, verified like any other answer; every AI
    section is cited so the reader can open it. With a reader role (the provider's `role`), the
    model instead writes the opening from the sections' own text, led by that reader's angle
    (config/roles.yaml); the record sentence stays, and if no role sentence survives the checks the
    stored summary is used."""
    p = B.profile(ctx.graph, bill_id)
    for prov in p["provisions"]:
        effects = ", ".join(B.FORCE_WORDS.get(f, f) for f in prov["effects"][:3])
        ans.citations[prov["id"]] = {**_prov_meta(ctx, prov["id"]), "kind": "provision",
                                     "fact": f"{p['bill']} {prov['section']} ({prov['heading']})"
                                             + (f": {effects}." if effects else ".")}
    blurb = B.blurb(p)
    sentences = [s["text"].rstrip() + "".join(f" [cite:{c}]" for c in s["cites"]) for s in blurb]
    bills = {b["bill"]: b["id"] for b in ctx.bills}
    ans.sentences, ans.rejected = verify(sentences, set(ans.citations), bills)
    ans.narration = "summary" if p["summary"] else "record"
    ans.route["bill_id"] = bill_id
    if getattr(tasks, "role_bill_model", False) and p["provisions"]:  # not for AAA staff: config/roles.yaml
        # The checked summary sentences first (each already cites its sections), then each section's
        # own words, past the "SEC. 2." boilerplate: the model reframes these, it adds nothing.
        facts = [{"cite": x["cites"][0], "also": x["cites"][1:], "kind": "provision", "fact": f"{p['bill']}: {x['text']}"}
                 for x in blurb if x["method"] == "model" and x["cites"]]
        for prov in p["provisions"][:8 - len(facts) if len(facts) < 4 else 4]:
            text = re.sub(r"^\W*(?:SECTION|SEC)\.?\s*\d+[A-Za-z.]*\s*", "", " ".join(str(ctx.graph.value(iri(prov["id"]), NAV.text) or "").split()))
            facts.append({"cite": prov["id"], "kind": "provision",
                          "fact": f"{p['bill']} {prov['section']}" + (f" ({prov['heading']})" if prov["heading"] else "")
                                  + f": \"{text[:ROLE_FACT_CHARS]}\""})
        # The reader's sections first (their lead codes and effects, config/roles.yaml); ties keep the
        # bill's own order. The model leads with fact 1, so this is what makes the views differ.
        lead = getattr(tasks, "role_lead", None) or {}
        by_id = {x["id"]: x for x in p["provisions"]}

        def weight(f: dict) -> int:
            secs = [by_id[c] for c in [f["cite"], *f.get("also", [])] if c in by_id]
            return (2 * sum(t["code"] in lead.get("codes", []) for s_ in secs for t in s_["topics"])
                    + sum(e in lead.get("effects", []) for s_ in secs for e in s_["effects"]))
        facts.sort(key=weight, reverse=True)
        try:
            led = tasks.narrate(question or f"Tell me about {p['bill']}", facts, as_reader=True)
        except Exception as exc:  # noqa: BLE001 - a failed model call keeps the stored summary
            log.warning("role narration failed (%s); keeping the stored summary", exc)
            led = []
        kept, dropped = verify(led, set(ans.citations), bills)
        if kept:
            record = [x["text"].rstrip() + "".join(f" [cite:{c}]" for c in x["cites"]) for x in blurb if x["method"] != "model"]
            ans.sentences = kept + verify(record, set(ans.citations), bills)[0]
            ans.rejected += dropped
            ans.narration = "provider"


def _choices(ctx, choices: list[str]) -> list[str]:
    """Follow-up choices; "*" (everything loaded) is followed by the three most common topics."""
    if "*" not in choices:
        return choices
    common = LS.compute(ctx.graph, LS.scope_all(ctx.graph))["by_topic"][:3]
    return ["*"] + [r["key"] for r in common]


def _retrieve(ctx, route: dict, search=None) -> list:
    """Hybrid (BM25 + embedding) section hits for the question's subject words, if the index is built,
    in the jurisdictions searched (codes; None: all)."""
    sem = getattr(ctx, "semantic", None)
    text = route.get("subject_text") or ""
    if sem is None or not text:
        return []
    hits = sem.search(text, k=12 if search is None else 200)  # a wide pool, so a small state keeps its hits
    if search is not None:
        jur = {b["id"]: b["jurisdiction"] for b in ctx.bills}
        hits = [h for h in hits if jur.get("/".join(h.provision.split("/")[:4])) in set(search)]
    return hits[:MAX_TEXT_HITS]


DEF_Q = re.compile(r"\bdefin(?:e|es|ed|ing|ition|itions)\b", re.I)
DEF_TERM = re.compile(r"\bdefin\w*\s+(?:of\s+|for\s+)?(?:the\s+(?:term\s+)?|an?\s+)?[\"“']?([a-z][a-z\- ]{1,60}?)[\"”']?"
                      r"\s*(?:\?|$|\b(?:in|across|by|under)\b)", re.I)
DEF_PASSIVE = re.compile(r"\b(?:how|where)\s+(?:is|are)\s+(?:the\s+(?:term\s+)?|an?\s+)?[\"“']?([a-z][a-z\- ]{1,60}?)[\"”']?"
                         r"\s+defined\b", re.I)
MAX_DEFINITIONS = 8


def _definition_term(question: str) -> str:
    """The term a "how do bills define X?" question asks about ("artificial intelligence" by default)."""
    if not DEF_Q.search(question):
        return ""
    m = DEF_PASSIVE.search(question) or DEF_TERM.search(question)
    term = (m.group(1).strip() if m else "").lower()
    if re.match(r"(?:in|across|by|under|state|states|bills?|laws?)\b", term):
        term = ""
    term = re.sub(r"^(?:the\s+term\s+|term\s+)", "", term)
    return "artificial intelligence" if term in ("", "it", "ai", "a i") else term


def _definitions(ans: Answer, ctx, question: str, search) -> bool:
    """For "how do bills define X?": cite the sections whose text defines X ("X" means ..., one per bill,
    spread across jurisdictions), quoting the definition itself, in place of loosely related sections
    the narrator would otherwise paraphrase as definitions. Returns False when no section defines X."""
    term = _definition_term(question)
    if not term:
        return False
    words = r"[\s\-]+".join(re.escape(w) for w in term.split())
    if term == "artificial intelligence":
        words = r"(?:artificial[\s\-]+intelligence|AI)(?:[\s\-]+(?:system|model|technology|tool))?s?"
    pat = re.compile(r"[\"“']" + words + r"[\"”']\s*(?:,[^.;]{0,60},\s*)?"
                     r"(?:means|has the (?:same )?meaning|refers to|is defined as|shall mean|includes)\b", re.I)
    jur = {b["id"]: b["jurisdiction"] for b in ctx.bills}
    wanted = set(search) if search is not None else None
    found: dict[str, tuple[str, int, int]] = {}  # bill id -> (provision, start, end)
    for p, text in ctx.graph.subject_objects(NAV.text):
        pid = str(ctx.graph.value(p, NAV.nodeId) or "")
        bill_id = "/".join(pid.split("/")[:4])
        if not pid or bill_id in found or bill_id not in jur or (wanted is not None and jur[bill_id] not in wanted):
            continue
        if (p, RDF.type, NAV.Provision) not in ctx.graph:
            continue
        text = str(text)
        m = pat.search(text)
        if not m:
            continue
        end = len(text)
        for stop in (re.compile(r"\.\s+(?=[\(\"“A-Z0-9])"), re.compile(r";\s")):
            s = stop.search(text, m.end())
            if s:
                end = min(end, s.start() + 1)
        found[bill_id] = (pid, m.start(), min(end, m.start() + 500))
    if not found:
        return False
    # One per jurisdiction first (federal and the biggest states lead), then more from the same places.
    order = sorted(found, key=lambda b: (jur[b] != "US-federal", -sum(1 for v in jur.values() if v == jur[b]), b))
    picked, seen = [], set()
    for b in order:
        if jur[b] not in seen:
            picked.append(b)
            seen.add(jur[b])
    picked += [b for b in order if b not in picked]
    ans.citations.clear()
    ans.readings.clear()
    for b in picked[:MAX_DEFINITIONS]:
        pid, s, e = found[b]
        meta = _prov_meta(ctx, pid)
        text = str(ctx.graph.value(iri(pid), NAV.text) or "")
        quote = text[s:e].strip()
        ans.citations[pid] = {**meta, "quote": quote, "start": s, "end": s + len(quote), "kind": "text",
                              "topic": f"definition of {term}",
                              "fact": f"{_where_in(meta)} defines \"{term}\": \"{quote}\""}
    ans.notes.append(f"{len(found)} loaded bills define \"{term}\"; {min(len(found), MAX_DEFINITIONS)} shown, "
                     "quoted from the bill text.")
    ans.route["definition_of"] = term
    return True


def _text_fact(ctx, h, subject: str) -> dict:
    meta = _prov_meta(ctx, h.provision)
    text = str(ctx.graph.value(iri(h.provision), NAV.text) or "")
    quote = text[h.start:h.end].strip()
    start = text.find(quote, h.start)
    snippet = quote if len(quote) <= 220 else quote[:220].rsplit(" ", 1)[0] + "…"
    return {**meta, "quote": quote, "start": start, "end": start + len(quote), "kind": "text", "topic": subject,
            "fact": f"{_where_in(meta)} discusses {subject}: \"{snippet}\""}


def _text_facts(ans: Answer, ctx, hits, route: dict) -> None:
    """Retrieved sections not already cited, as facts quoting their best-matching passage."""
    subject = route.get("subject_shown") or route.get("subject_text") or route.get("subject") or "this subject"
    for h in hits:
        if h.provision not in ans.citations:
            ans.citations[h.provision] = _text_fact(ctx, h, subject)


def _latest(ctx, bill_id: str) -> str:
    return str(ctx.graph.value(iri(bill_id), NAV.latestAction) or "")


def _bill_ids_cited(ans: Answer, ctx) -> list[str]:
    ids = {b["id"] for b in ctx.bills}
    return list(dict.fromkeys(b for p, v in ans.citations.items() if (b := v.get("bill_id") or _bill_of(p, ids))))


def _keep_bills(ans: Answer, keep) -> None:
    """Drop the cited provisions of bills the status filter leaves out."""
    for pid in [p for p, v in ans.citations.items() if v.get("bill_id") and not keep(v["bill_id"])]:
        ans.citations.pop(pid)
        ans.readings.pop(pid, None)


def _label_list(ctx, ids: list[str], n: int = 6) -> str:
    labels = {b["id"]: b["bill"] for b in ctx.bills}
    names = [labels.get(b, b) for b in ids]
    return ", ".join(names[:n]) + (f" and {len(names) - n} more" if len(names) > n else "")


MAX_STATUS_BILLS = 12  # bills a status-filtered answer lists one by one


def _status_bills(ans: Answer, ctx, provs: list[str]) -> None:
    """One citation per bill the status filter kept (its first section), so each gets a card."""
    ids = {b["id"] for b in ctx.bills}
    first = {}
    for p in provs:
        b = _bill_of(p, ids)
        if b and b not in first:
            first[b] = p
    ans.route["status_bills"] = list(first)
    for b, p in list(first.items())[:MAX_STATUS_BILLS]:
        if not any(v.get("bill_id") == b for v in ans.citations.values()):
            meta = _prov_meta(ctx, p)
            ans.citations[p] = {**meta, "kind": "status",
                                "fact": f"{meta['bill']}'s latest action: {_latest(ctx, b) or 'none recorded'}."}


def _status_finding(ans: Answer, ctx, search, wanted: str) -> None:
    """What the status filter kept, counted from the bills' latest actions."""
    word = {"law": "enacted", "pending": "still pending", "vetoed": "vetoed", "failed": "failed"}[wanted]
    ids = ans.route.get("status_bills") or _bill_ids_cited(ans, ctx)
    where = _where(ctx, search)
    pool = [b["id"] for b in ctx.bills if b["jurisdiction"] in set(search)]
    n_all = sum(1 for b in pool if ST.bill_status(_latest(ctx, b)) == wanted)
    if not ids:
        ans.findings.append(f"None of the matching {where + ' ' if where else ''}bills is {word} "
                            f"({n_all} of the {len(pool)} loaded {where + ' ' if where else ''}bills are).")
        return
    if wanted == "law":  # with the date each takes effect, when its latest action states one
        from datetime import date as _date
        today = getattr(ctx, "today", None) or _date.today()
        labels = {b["id"]: b["bill"] for b in ctx.bills}

        def named(b):
            e = ST.effective_date(_latest(ctx, b), today)
            when = "" if not e else f" ({'in effect since' if e <= today else 'takes effect'} {e.strftime('%B')} {e.day}, {e.year})"
            return labels.get(b, b) + when
        n = MAX_STATUS_BILLS
        shown = ", ".join(named(b) for b in ids[:n]) + (f" and {len(ids) - n} more" if len(ids) > n else "")
        ans.findings.append(f"Showing enacted bills only, by their latest action: {shown}.")
        return
    ans.findings.append(f"Showing {word} bills only, by their latest action ({len(ids)}): "
                        f"{_label_list(ctx, ids, MAX_STATUS_BILLS)}.")


def _now_finding(ans: Answer, ctx) -> None:
    """"Right now": the cited bills split into in force and pending (vetoed and failed counted)."""
    from datetime import date as _date
    today = getattr(ctx, "today", None) or _date.today()
    ids = _bill_ids_cited(ans, ctx)
    if not ids:
        return
    by = {}
    for b in ids:
        by.setdefault(ST.bill_status(_latest(ctx, b)), []).append(b)
    law, later = [], []
    for b in by.get("law", []):
        eff = ST.effective_date(_latest(ctx, b), today)
        (later if eff and eff > today else law).append((b, eff))
    labels = {b["id"]: b["bill"] for b in ctx.bills}
    parts = [f"In force: {_label_list(ctx, [b for b, _ in law]) if law else 'none of the matching bills'}."]
    if later:
        parts.append("Enacted, not yet in effect: " + ", ".join(f"{labels.get(b, b)} (takes effect "
                                                                f"{e.strftime('%B')} {e.day}, {e.year})" for b, e in later) + ".")
    parts.append(f"Pending: {_label_list(ctx, by['pending']) if by.get('pending') else 'none'}.")
    dead = by.get("vetoed", []) + by.get("failed", [])
    if dead:
        parts.append(f"Not law: {len(dead)} vetoed or failed ({_label_list(ctx, dead, 3)}).")
    ans.findings.append(" ".join(parts))


def _landscape(ans: Answer, ctx, search, codes, concepts, terms, hits, overall: bool,
               include_pending: bool = True, keep=None) -> None:
    """Counts over the matching provisions (or everything loaded), narrated with cited examples."""
    g = ctx.graph
    if overall:
        provs = LS.scope_all(g, search)
        subject = ""
    else:
        info = list(terms.term) if terms is not None and not terms.empty else []
        df = (Q.lookup(g, search, topics=codes, concepts=concepts, impact_terms=info, include_pending=include_pending)
              if (codes or concepts or info) else pd.DataFrame(columns=["provId"]))
        provs = list(dict.fromkeys(list(df.provId) + [h.provision for h in hits]))
        subject = ans.route.get("subject_shown") or ans.route.get("subject_text") or ans.route.get("subject") or ""
    if keep is not None:  # the status filter: only provisions of bills it keeps
        ids = {b["id"] for b in ctx.bills}
        provs = [p for p in provs if (b := _bill_of(p, ids)) and keep(b)]
    data = LS.compute(g, provs, include_pending=include_pending)
    ans.landscape = LS.chart(data, L.label)
    if keep is not None:  # a filtered answer lists every bill it kept, each cited to its first section
        _status_bills(ans, ctx, provs)
    for examples, fact in LS.facts(data, subject, L.label, where=_where(ctx, search)):
        # Facts are keyed by their main cite, so each needs one not already used by another fact.
        cite = next((p for p in examples if p not in ans.citations), None)
        if cite is None:
            continue
        if fact.get("per_bill"):  # names several bills: also cite one provision of each other bill
            also = [ps[0] for ps in fact.pop("per_bill") if cite not in ps]
        else:
            also = [p for p in examples if p != cite][:2]
        ans.citations[cite] = {**_prov_meta(ctx, cite), **fact, "also": also}
        for p in also:
            if p not in ans.citations:
                ans.cell_citations.setdefault(p, _prov_meta(ctx, p))
    hit_by = {h.provision: h for h in hits}
    for r in data["top_bills"][:3]:  # show the matched passage for top bills found by text search
        p = r["provisions"][0]
        if p in hit_by and ans.citations.get(p, {}).get("kind") == "landscape":
            t = _text_fact(ctx, hit_by[p], subject)
            ans.citations[p].update(quote=t["quote"], start=t["start"], end=t["end"])


def summarize(ctx, tasks, *, topic: str = "", bill_ids=(), fallback=None) -> Answer:
    """A cited summary of a topic (a taxonomy code or a term, answered as a lookup) or of named
    bills (one fact per bill: final topic, topics, legal-effect cues). Unknown bills are skipped;
    `ans.route["unknown"]` lists them."""
    if topic:
        return ask(f"Which bills address {topic}?", ctx, tasks, fallback=fallback)
    labels = {b["id"]: b["bill"] for b in ctx.bills}
    resolved = {b: b if b in labels else next(iter(_bill_ids([b], ctx)), None) for b in bill_ids}  # id or label
    ids = list(dict.fromkeys(i for i in resolved.values() if i))
    question = "Summarize " + ", ".join(labels[i] for i in ids)
    ans = Answer(question, {"type": "summary", "bills": [labels[i] for i in ids],
                            "unknown": [b for b, i in resolved.items() if not i]})
    if not ids:  # an empty VALUES block isn't valid SPARQL
        return ans
    _comparison(ans, ctx, ids, [])
    _narrate(ans, question, ctx, tasks, fallback)
    return ans


def _narrate(ans: Answer, question: str, ctx, tasks, fallback=None) -> None:
    """Sentences over ans.citations: the provider writes them, the verifier keeps only cited ones,
    and if none survive (or the provider fails) `fallback` builds them from the facts."""
    facts = ans.citations
    fact_list = [{"cite": k, **v} for k, v in facts.items()]
    sentences = []
    if facts:
        try:
            sentences = tasks.narrate(question, fact_list)
        except Exception as exc:  # noqa: BLE001 - a failed model call must not lose the computed answer
            log.warning("narration failed (%s); using the fallback", exc)
    valid = set(facts) | {i for v in facts.values() for i in v.get("also", [])}
    bills = {b["bill"]: b["id"] for b in ctx.bills}
    ans.sentences, ans.rejected = verify(sentences, valid, bills)
    ans.narration = "provider"
    if facts:
        log.info("narration: %d sentences, %d kept, %d rejected by the citation verifier",
                 len(sentences), len(ans.sentences), len(ans.rejected))
    if facts and not ans.sentences:  # nothing usable: build the answer from the computed facts
        ans.narration = "fallback"
        made = fallback(fact_list) if fallback else [f"{f['fact']} [cite:{f['cite']}]" for f in fact_list[:6]]
        ans.sentences, dropped = verify(made, valid, bills)
        if dropped:  # a template that fails the verifier is a bug; keep the plain cited facts instead
            log.error("fallback sentences failed verification: %s", dropped)
            ans.sentences = [f"{f['fact']} [cite:{f['cite']}]" for f in fact_list[:6]]
    ans.sentences = merge_repeats(ans.sentences)
    if line := missed_bills_line(ans.sentences, facts, bills):
        ans.sentences.append(line)


def merge_repeats(sentences: list[str]) -> list[str]:
    """One sentence per wording: two sections with the same label and heading (a section split in
    two) would otherwise read as the same sentence twice. Their cites are merged."""
    out, at = [], {}
    for s in sentences:
        key = CITE.sub("", s).strip()
        if key not in at:
            at[key] = len(out)
            out.append(s)
            continue
        k = at[key]
        extra = [c for c in CITE.findall(s) if c not in CITE.findall(out[k])]
        out[k] = out[k].rstrip() + "".join(f" [cite:{c}]" for c in extra)
    return out


def _place(code: str, names: dict) -> str:
    """"US-CA" or "california" -> "California"."""
    if code == "state":
        return "State"
    name = names["states"].get(code) or next((n for n in names["states"].values() if n.lower() == code.lower()), code)
    return " ".join(w if w == "of" else w[:1].upper() + w[1:] for w in name.split())


def _join_or(items: list[str], word: str = "or") -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {word} " + items[-1] if items else ""


def _focus(ans: Answer, ctx, route: dict, question: str) -> None:
    """Rank a lookup's sections by the question's key terms and say what nothing loaded contains."""
    fo = getattr(ctx, "focus", None)
    if fo is None or not ans.citations:
        return
    terms = F.key_terms(route.get("subject_shown") or route.get("subject_text") or question)
    absent = fo.absent(terms)
    if absent:
        ans.findings.append(f"None of the {len(ctx.bills)} loaded bills mentions {_join_or(absent)}, so nothing "
                            "below answers that directly; these are the closest related sections.")
    first: list[str] = []
    req = F.requirement(question)
    rterms = F.key_terms(req)
    if len(rterms) >= 2:
        full = [pid for pid in ans.citations if len(fo.covers(pid, rterms)) == len(rterms)]
        if full:
            first = full
        elif not any(len(fo.covers(pid, rterms)) == len(rterms) for pid in fo.stems):
            pool, n = fo.best_cover(rterms, list(ans.citations))
            if n == 0:
                pool, n = fo.best_cover(rterms)
            if n:
                closest = pool[0]
                have = fo.covers(closest, rterms)
                lacks = [w for _, w in rterms if w not in have]
                if closest not in ans.citations:
                    m = _prov_meta(ctx, closest)
                    ans.citations[closest] = {**m, "kind": "closest",
                                              "fact": f"{m['bill']} {m['section']} ({m['heading']}) mentions "
                                                      f"{_join_or(have, 'and')} but not {_join_or(lacks)}."}
                first = [closest]
            closest_has = fo.covers(first[0], rterms) if first else []
            ans.findings.append(f"No loaded bill section requires {req.rstrip('.')}: none mentions "
                                f"{_join_or([w for _, w in rterms], 'and')} together."
                                + (f" The closest, first below, mentions {_join_or(closest_has, 'and')} but not "
                                   f"{_join_or([w for _, w in rterms if w not in closest_has])}." if closest_has else ""))
    dense = {}
    sem = getattr(ctx, "semantic", None)
    text = route.get("subject_text") or ""
    if sem is not None and text:
        dense = {h.provision: (h.dense, h.bm25) for h in sem.sections.search(text, sem.qvecs(text), len(sem.sections.ids))}
    order = list(ans.citations)
    boost = {F.stem(w) for k in route.get("keywords", []) for w in re.findall(r"[a-z]+", k.lower())} - F.FILLER
    if len(terms) < 3 and not route.get("topics") and not first:
        return  # a short, specific question: the topic-label order from the query stands
    # Equal blend of key-term weight and embedding similarity, each scaled to 0-1 over the candidates:
    # word overlap alone favors long sections that share a long question's context words.
    w = {pid: fo.weight(pid, terms, boost) for pid in order}
    d = {pid: dense.get(pid, (0.0, 0.0))[0] for pid in order}
    span = lambda v: (min(v.values()), (max(v.values()) - min(v.values())) or 1.0)  # noqa: E731
    (w0, ws), (d0, ds) = span(w), span(d)
    score = {pid: (w[pid] - w0) / ws + ((d[pid] - d0) / ds if dense else 0.0) for pid in order}
    ranked = sorted(order, key=lambda pid: (pid not in first, -round(score[pid], 4), order.index(pid)))
    if route.get("topics") and dense and len(ranked) > BROAD_KEEP:  # codes came from a broad semantic match
        t = sem.t
        if terms and len(absent) == len(terms):  # nothing loaded uses the question's own words: closest few only
            keep = ranked[:BROAD_KEEP]
        else:
            keep = [pid for pid in ranked if pid in first or fo.covers(pid, terms)
                    or dense.get(pid, (0, 0))[0] >= t.section_dense or dense.get(pid, (0, 0))[1] >= t.section_bm25]
        ranked = keep if len(keep) >= BROAD_KEEP else ranked[:max(BROAD_KEEP, len(keep))]
        dropped = len(order) - len(ranked)
        if dropped:
            ans.notes.append(f"{dropped} more loosely related sections left out.")
    ans.citations = {pid: ans.citations[pid] for pid in ranked}
    ans.readings = {pid: r for pid, r in ans.readings.items() if pid in ans.citations}


def _law_status(ans: Answer, ctx, question: str) -> None:
    """When the question asks about law, say which matching bills are law and which are proposals;
    when it asks for guidance or regulations, say the database holds bills only."""
    if NON_LEGISLATIVE.search(question):
        ans.findings.append("The database holds bills only: no regulations, agency guidance or other "
                            "non-legislative material is loaded.")
    if not LAW_WORDS.search(question) or not ans.citations:
        return
    g = ctx.graph
    bill_ids = list(dict.fromkeys(v["bill_id"] for v in ans.citations.values() if v.get("bill_id")))
    law = [b for b in bill_ids if "Became Public Law" in str(g.value(iri(b), NAV.latestAction) or "")]
    if not law:
        ans.findings.append(f"Existing law: none. None of the {len(bill_ids)} matching bills has become law; all "
                            "are proposals still moving through Congress.")
    else:
        ans.findings.append(f"Existing law: {len(law)} of the {len(bill_ids)} matching bills "
                            f"{'has' if len(law) == 1 else 'have'} been enacted (marked Law below). Proposed: the other "
                            f"{len(bill_ids) - len(law)}.")


def _subject_bills(ctx, route: dict, search, include_pending: bool) -> set[str] | None:
    """Bills about the question's subject (topic codes, vocabulary terms, retrieval), or None when
    the question names no subject (then every bill counts)."""
    titles = code_titles(ctx.graph)
    codes = [c for c in route.get("codes", []) if c in titles]
    concepts = sorted({m.concept_id for k in route.get("keywords", []) for m in ctx.matcher._raw(k)})
    hits = _retrieve(ctx, route, search) if route.get("subject_text") else []
    if not codes and not concepts and not hits:
        return None
    provs = set(h.provision for h in hits)
    if codes or concepts:
        df = Q.lookup(ctx.graph, search, topics=codes, concepts=concepts, impact_terms=[], include_pending=include_pending)
        provs |= set(df.provId) if not df.empty else set()
    ids = {b["id"] for b in ctx.bills}
    return {_bill_of(p, ids) for p in provs} - {None}


def _recent(ans: Answer, ctx, route: dict, search, include_pending: bool = True) -> None:
    """Bills with activity in the window, newest first: introduced, latest action, a new text
    version, sections that changed in it. Each bill is cited to a provision (a changed one first)."""
    from datetime import date as _date
    from navigator.slice import timeframe as T
    g = ctx.graph
    today = getattr(ctx, "today", None) or _date.today()
    w = route.get("window")
    win = (T.Window(_date.fromisoformat(w["start"]), _date.fromisoformat(w["end"]), w["label"], "")
           if w else T.default_window(today))
    if not w:
        ans.notes.append(f"No time named: showing {win.label}. Name a window (\"this week\", \"since October 1\") to change it.")
    jur = set(search)
    subject = _subject_bills(ctx, route, search, include_pending)
    rows = []
    for b in ctx.bills:
        if b["jurisdiction"] not in jur or (subject is not None and b["id"] not in subject):
            continue
        node = iri(b["id"])
        p = B.profile(g, b["id"])
        if not p or not p["provisions"]:
            continue
        events = []
        if win.contains(p["introduced"]):
            events.append((p["introduced"], f"was introduced on {B.nice_date(p['introduced'])}"))
        if win.contains(p["latest_date"]) and p["latest_action"]:
            events.append((p["latest_date"], f"{'and had its' if events else 'had its'} latest action on "
                                             f"{B.nice_date(p['latest_date'])}: {p['latest_action'].rstrip('.')}"))
        new_versions = [v for v in p["versions"][1:] if win.contains(v["date"])]
        for v in new_versions:
            events.append((v["date"], f"a new text version ({v['name']}) on {B.nice_date(v['date'])}"))
        changed = [x for x in p["provisions"] if x.get("change") == "changed"] if new_versions else []
        if changed:
            events.append((new_versions[-1]["date"], "changed in it: " + _join_or([x["section"] for x in changed], "and")))
        if not events:
            continue
        events.sort(key=lambda e: e[0])
        cite = (changed[0] if changed else p["provisions"][0])["id"]
        rows.append({"bill": p, "when": events[-1][0], "events": events, "cite": cite,
                     "introduced": any("introduced" in e[1] for e in events), "versions": bool(new_versions)})
    newest = max((str(o) for o in g.objects(None, NAV.retrievedAt)), default="")
    if newest:
        ans.findings.append(f"Bills are as current as the newest data loaded, retrieved {B.nice_date(newest[:10])}.")
    if not rows:
        ans.findings.append(f"No loaded bill{' on this subject' if subject is not None else ''} had activity {win.label}.")
        return
    rows.sort(key=lambda r: (r["when"], r["bill"]["bill"]), reverse=True)
    n, intro, vers = len(rows), sum(r["introduced"] for r in rows), sum(r["versions"] for r in rows)
    # The count is computed over every matching bill, so it is a finding; each bill gets its own cited sentence.
    parts = [f"{intro} newly introduced" if intro else "",
             f"{n - intro} earlier bill{'s' if n - intro != 1 else ''} acted on" if n - intro else "",
             f"{vers} with a new text version" if vers else ""]
    ans.findings.append(f"{n} loaded bill{'s' if n != 1 else ''}{' on this subject' if subject is not None else ''} "
                        f"had activity {win.label}: {', '.join(x for x in parts if x)}. Newest first below.")
    for r in rows[:MAX_RECENT]:
        p = r["bill"]
        title = f"the {p['title']}" if not p["title"].startswith("To ") else p["title"][0].lower() + p["title"][1:].rstrip(".")
        text = ""
        for e in r["events"]:  # "...introduced on X and had its latest action on Y; a new text version ..."
            text += (" " if e[1].startswith("and ") else "; ") + e[1] if text else e[1]
        fact = f"{p['bill']} ({title}) {text}."
        ans.citations[r["cite"]] = {**_prov_meta(ctx, r["cite"]), "kind": "recent_bill", "fact": fact, "when": r["when"]}
    if n > MAX_RECENT:
        ans.notes.append(f"{n - MAX_RECENT} more bills had activity {win.label}; the count above includes them.")
    ans.route["window"] = win.as_dict()


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def _section_diff(ctx, pa: dict, pb: dict) -> str:
    """How two companions' AI sections line up: same heading (or near-identical text), then word
    for word or not."""
    g = ctx.graph
    text = lambda pid: _norm(str(g.value(iri(pid), NAV.text) or ""))  # noqa: E731
    left = {x["id"]: x for x in pb["provisions"]}
    same, changed, only_a = 0, [], []
    for x in pa["provisions"]:
        match = next((y for y in left.values() if _norm(y["heading"]) == _norm(x["heading"])), None)
        if match is None:
            best = max(left.values(), key=lambda y: difflib.SequenceMatcher(None, text(x["id"]), text(y["id"])).quick_ratio(),
                       default=None)
            if best and difflib.SequenceMatcher(None, text(x["id"]), text(best["id"])).ratio() >= 0.8:
                match = best
        if match is None:
            only_a.append(x["section"])
            continue
        left.pop(match["id"])
        ratio = difflib.SequenceMatcher(None, text(x["id"]), text(match["id"]), autojunk=False).ratio()
        if ratio >= 0.97:
            same += 1
        else:
            changed.append(f"{x['section']} ({round(ratio * 100)}% the same)")
    total = len(pa["provisions"])
    parts = [f"{same} of {total} AI section{'s' if total != 1 else ''} in {pa['bill']} match {pb['bill']} word for word"]
    if changed:
        parts.append(f"{_join_or(changed, 'and')} differ{'s' if len(changed) == 1 else ''}")
    if only_a:
        parts.append(f"{_join_or(only_a, 'and')} appear{'s' if len(only_a) == 1 else ''} only in {pa['bill']}")
    if left:
        parts.append(f"{_join_or([y['section'] for y in left.values()], 'and')} "
                     f"appear{'s' if len(left) == 1 else ''} only in {pb['bill']}")
    return "; ".join(parts)


def _status_phrase(p: dict) -> str:
    when = B.nice_date(p["latest_date"]) if p.get("latest_date") else ""
    action = (p.get("latest_action") or "no action recorded").rstrip(".")
    return f"{action}{f' ({when})' if when else ''}"


def _companions(ans: Answer, ctx, named: list[str]) -> None:
    """House and Senate versions of the same bill, compared; each pair counts once."""
    g = ctx.graph
    pairs = sorted({tuple(sorted((str(g.value(a, NAV.nodeId)), str(g.value(b, NAV.nodeId)))))
                    for a, b in g.subject_objects(NAV.companionOf)})
    if named:
        pairs = [pr for pr in pairs if set(pr) & set(named)]
    labels = {b["id"]: b["bill"] for b in ctx.bills}
    if not pairs:
        who = _join_or([labels.get(b, b) for b in named], "and") if named else "Any of the loaded bills"
        ans.findings.append(f"{who} {'has' if len(named) <= 1 else 'have'} no House or Senate companion among the "
                            f"{len(ctx.bills)} loaded bills (companions are found by near-identical text).")
        return
    if not named:
        ans.findings.append(f"{len(pairs)} pair{'s' if len(pairs) != 1 else ''} of the {len(ctx.bills)} loaded bills "
                            f"{'are' if len(pairs) != 1 else 'is'} House and Senate versions of the same bill, found by "
                            f"near-identical text. Counting each pair once, the loaded bills are "
                            f"{len(ctx.bills) - len(pairs)} distinct policy developments, not {len(ctx.bills)}.")
    for a, b in pairs:
        pa, pb = B.profile(g, a), B.profile(g, b)
        if pb["chamber"] == "House" and pa["chamber"] != "House":
            pa, pb = pb, pa
        if not pa["provisions"] or not pb["provisions"]:
            continue
        ca, cb = pa["provisions"][0]["id"], pb["provisions"][0]["id"]
        who = lambda p: p["sponsors"][0] if p["sponsors"] else "no sponsor recorded"  # noqa: E731
        com = lambda p: p["committees"][0] if p["committees"] else "no committee recorded"  # noqa: E731
        same_title = pa["title"] == pb["title"]
        ans.citations[ca] = {**_prov_meta(ctx, ca), "kind": "companion", "also": [cb], "pair": [pa["bill"], pb["bill"]],
                             "fact": f"{pa['bill']} and {pb['bill']} are the {pa['chamber'] or 'House'} and "
                                     f"{pb['chamber'] or 'Senate'} versions of the same bill"
                                     + (f" ({pa['title']})" if same_title else f" (“{pa['title']}” and “{pb['title']}”)")
                                     + f", one policy development: {pa['bill']} is sponsored by {who(pa)} and "
                                       f"{pb['bill']} by {who(pb)}."}
        ans.citations[cb] = {**_prov_meta(ctx, cb), "kind": "companion", "also": [ca], "pair": [pa["bill"], pb["bill"]],
                             "fact": f"Status: {pa['bill']}, {_status_phrase(pa)}; {pb['bill']}, {_status_phrase(pb)}. "
                                     f"Committees: {pa['bill']} went to the {com(pa)}, {pb['bill']} to the {com(pb)}. "
                                     f"Text: {_section_diff(ctx, pa, pb)}."}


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


def _lookup(ans: Answer, ctx, search, codes, concepts, terms: pd.DataFrame, enacted_only: bool,
            include_pending: bool = True) -> None:
    info = {str(t.term): t for t in terms.itertuples(index=False)}
    df = Q.lookup(ctx.graph, search, topics=codes, concepts=concepts, impact_terms=list(info),
                  include_pending=include_pending)
    ans.tick("lookup.query")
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
                              "bill": r.billLabel, "bill_id": r.billId, "section": r.section, "heading": r.heading,
                              "url": r.url, "quote": r.quote, "start": int(r.start), "end": int(r.end),
                              "on_boundary": bool(r.onBoundary), "kind": "topic",
                              "labels": [{"code": str(c).rsplit("/", 1)[1], "status": st, "confidence": conf}
                                         for c, st, conf in grp[["code", "status", "confidence"]].drop_duplicates()
                                         .itertuples(index=False)]}
        if bool(r.onBoundary):
            ans.readings[pid] = _readings(ctx, pid)
    ans.tick("lookup.topics")
    _impact_facts(ans, ctx, df[df.matchedBy == "impact"] if not df.empty else df, info)
    ans.tick("lookup.impact")
    concept_rows = df[df.matchedBy == "concept"] if not df.empty else df
    if topic_rows.empty and not ans.citations and not concept_rows.empty:  # only vocabulary matches
        for pid, grp in concept_rows.groupby("provId", sort=False):
            r = grp.iloc[0]
            ans.citations[pid] = {"fact": f"{r.billLabel} {r.section} ({r.heading}) mentions \"{r.quote}\".",
                                  "bill": r.billLabel, "bill_id": r.billId, "section": r.section, "heading": r.heading,
                                  "url": r.url, "quote": r.quote, "start": int(r.start), "end": int(r.end),
                                  "on_boundary": bool(r.onBoundary), "kind": "concept",
                                  "terms": sorted(set(grp["quote"]))}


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
            if all(u["term"] != t.label for u in used):
                used.append({"term": t.label, "quote": quote, "group": str(t.group), "impact": str(t.impact),
                             "why": str(t.why)})
        used = used[:3]
        wording = "; ".join(f'"{u["quote"]}" ({u["group"]}, {u["impact"]} impact: {u["why"]})' for u in used)
        if pid in ans.citations:  # already cited for a topic: add the wording to that fact
            ans.citations[pid]["fact"] += f" Arbitration impact wording: {wording}."
            ans.citations[pid]["wording"] = used
            continue
        ans.citations[pid] = {"fact": f"{r.billLabel} {r.section} ({r.heading}) addresses arbitration and uses "
                                      f"arbitration impact wording: {wording}.",
                              "bill": r.billLabel, "bill_id": r.billId, "section": r.section, "heading": r.heading,
                              "url": r.url, "quote": r.quote, "start": int(r.start), "end": int(r.end),
                              "on_boundary": bool(r.onBoundary), "kind": "impact", "wording": used}
        if bool(r.onBoundary):
            ans.readings[pid] = _readings(ctx, pid)


def _readings(ctx, prov_id: str) -> list[dict]:
    g, out = ctx.graph, []
    for r in g.objects(iri(prov_id), NAV.hasReading):
        out.append({"id": str(r).split("/id/", 1)[1], "label": str(g.value(r, NAV.readingLabel)),
                    "text": str(g.value(r, NAV.readingText)), "note": "placeholder - not TORF"})
    return sorted(out, key=lambda r: r["label"])


def _place_comparison(ans: Answer, ctx, search, codes, concepts, route: dict, include_pending: bool = True) -> None:
    """Two or more places side by side on the question's subject: per place, how many loaded bills
    address it, across how many sections, under which topics, and the closest match (each cited). A
    place with nothing on the subject is said plainly. No subject: each place's whole landscape."""
    g = ctx.graph
    subject = route.get("subject_shown") or route.get("subject_text") or ""
    jur = {b["id"]: b["jurisdiction"] for b in ctx.bills}
    by_place: dict[str, list[str]] = {j: [] for j in search}
    if codes or concepts:
        df = Q.lookup(g, search, topics=codes, concepts=concepts, impact_terms=[], include_pending=include_pending)
        for j, pid in df[["jurCode", "provId"]].itertuples(index=False):
            by_place.setdefault(j, []).append(pid)
    for h in _retrieve(ctx, route, search):
        by_place.setdefault(jur.get("/".join(h.provision.split("/")[:4]), ""), []).append(h.provision)
    if not subject and not codes and not concepts:
        by_place = {j: LS.scope_all(g, [j], labeled=False) for j in search}  # every bill counts, labeled or not
    label = lambda j: ctx.config["jurisdictions"].get(j, {}).get("label", j)  # noqa: E731
    what = subject or "AI"
    places = sorted(search, key=label)
    table = {"subject": what, "columns": [label(j) for j in places], "rows": {}}
    for k, j in enumerate(places):
        provs = list(dict.fromkeys(by_place.get(j, [])))
        data = LS.compute(g, provs, include_pending=include_pending) if provs else None
        for row, cell in _place_column(ans, ctx, provs, data).items():
            table["rows"].setdefault(row, [{"text": "", "cites": []} for _ in places])[k] = cell
        if not provs:
            ans.findings.append(f"No loaded {label(j)} bill addresses {what}.")
            continue
        top = data["top_bills"][:3]
        cite = top[0]["provisions"][0]
        meta = _prov_meta(ctx, cite)
        topics = [L.label(t["key"]) for t in data["by_topic"][:2]]
        under = f", mostly under {_join_or(topics, 'and')}" if topics else ""
        others = [r["bill"] for r in top[1:3]]
        also_named = f" Other bills: {_join_or(others, 'and')}." if others else ""
        n_b, n_p = data["bills"], data["provisions"]
        all_laws = _bills_with_status(ctx, provs, "law")
        laws = all_laws[:4]
        # The total is stated, or the model counts the names it is shown ("Montana has four").
        in_force = (f" In force: {len(all_laws)} {'bill' if len(all_laws) == 1 else 'bills'}, including "
                    f"{_join_or([b for b, _ in laws], 'and')}." if laws else " None of them is law yet.")
        fact = (f"{label(j)}: {n_b} loaded {'bill addresses' if n_b == 1 else 'bills address'} {what} across "
                f"{n_p} {'section' if n_p == 1 else 'sections'}{under}; the closest match is {_where_in(meta)}."
                f"{also_named}{in_force}")
        also = list(dict.fromkeys([r["provisions"][0] for r in top[1:3]] + [p for _, p in laws]))
        also = [p for p in also if p != cite]
        ans.citations[cite] = {**meta, "kind": "place", "fact": fact, "also": also}
        for p in also:
            ans.cell_citations.setdefault(p, _prov_meta(ctx, p))
    ans.places = {**table, "rows": [{"label": r, "cells": table["rows"][r]} for r in PLACE_ROWS if r in table["rows"]]}


PLACE_ROWS = ("Bills on the subject", "In force (law)", "Pending", "Vetoed or failed", "Legal effect", "Main topics",
              "Closest match")
PLACE_LIST = 5  # bills named in one cell; the rest are counted


def _bills_with_status(ctx, provs: list[str], wanted: str) -> list[tuple[str, str]]:
    """(bill label, its first matching provision) for the bills among `provs` with that status,
    the ones with the most matching sections first."""
    labels = {b["id"]: b["bill"] for b in ctx.bills}
    first, count = {}, {}
    for p in provs:
        b = "/".join(p.split("/")[:4])  # "us-ca/2025-2026/sb/53/sec-2" -> its bill
        if b in labels:
            first.setdefault(b, p)
            count[b] = count.get(b, 0) + 1
    keep = [b for b in first if ST.bill_status(_latest(ctx, b)) == wanted]
    return [(labels[b], first[b]) for b in sorted(keep, key=lambda b: (-count[b], labels[b]))]


def _place_column(ans: Answer, ctx, provs: list[str], data: dict | None) -> dict[str, dict]:
    """One place's cells for the side-by-side table: {row: {text, cites}}, from its matching
    provisions and their counts (landscape.compute); every cited provision is added to the answer's
    citations so its bill gets a card."""
    def cell(text, cites):
        for c in cites:
            ans.cell_citations.setdefault(c, _prov_meta(ctx, c))
        return {"text": text, "cites": list(dict.fromkeys(cites))}

    def listed(rows, every=False):
        """`every`: cite each bill (the UI shows the first few and expands to the rest); else the
        first PLACE_LIST are named and cited and the rest counted."""
        if not rows:
            return cell("None loaded", [])
        names = ", ".join(b for b, _ in rows[:PLACE_LIST]) + (f" and {len(rows) - PLACE_LIST} more" if len(rows) > PLACE_LIST else "")
        out = cell(f"{len(rows)}: {names}", [p for _, p in (rows if every else rows[:PLACE_LIST])])
        if every:
            out["items"] = [cell(b, [p]) for b, p in rows]
        return out

    if not provs:
        return {r: cell("Nothing loaded on this subject" if r == PLACE_ROWS[0] else "", []) for r in PLACE_ROWS}
    top = data["top_bills"]
    topics = data["by_topic"][:3]
    meta = _prov_meta(ctx, top[0]["provisions"][0])
    n_b, n_p = data["bills"], data["provisions"]
    return {
        PLACE_ROWS[0]: cell(f"{n_b} {'bill' if n_b == 1 else 'bills'}, {n_p} {'section' if n_p == 1 else 'sections'}",
                            [t["provisions"][0] for t in top[:3]]),
        PLACE_ROWS[1]: listed(_bills_with_status(ctx, provs, "law"), every=True),  # the laws are what's compared
        PLACE_ROWS[2]: listed(_bills_with_status(ctx, provs, "pending")),
        PLACE_ROWS[3]: listed(_bills_with_status(ctx, provs, "vetoed") + _bills_with_status(ctx, provs, "failed")),
        PLACE_ROWS[4]: cell(LS.effect_phrase({k: data["effect"][k]["provisions"] for k in LS.SPLIT}),
                            [data["effect"][k]["examples"][0] for k in LS.SPLIT if data["effect"][k]["examples"]]),
        PLACE_ROWS[5]: cell(", ".join(f"{L.label(t['key'])} ({t['count']})" for t in topics) or "None labeled",
                            [t["provisions"][0] for t in topics if t["provisions"]]),
        PLACE_ROWS[6]: cell(_where_in(meta), [top[0]["provisions"][0]]),
    }


def _where_in(meta: dict) -> str:
    """ "CA SB 1106 Sec. 2 (Definitions)", or without the parentheses when the section has no heading."""
    return f"{meta['bill']} {meta['section']}" + (f" ({meta['heading']})" if meta.get("heading") else "")


def _prov_meta(ctx, pid: str) -> dict:
    """Citation fields for a provision cited without a specific span (opening words of the section)."""
    g, p = ctx.graph, iri(pid)
    bill = g.value(p, NAV.partOf) or next(g.subjects(NAV.hasProvision, p), None)
    text = str(g.value(p, NAV.text) or "")
    end = min(len(text), 300)
    boundary = g.value(p, NAV.onBoundary)
    return {"bill": str(g.value(bill, RDFS.label)), "bill_id": str(g.value(bill, NAV.nodeId)),
            "section": str(g.value(p, NAV.sectionLabel)), "heading": str(g.value(p, NAV.heading) or ""),
            "url": str(g.value(bill, NAV.sourceURL) or ""), "quote": text[:end], "start": 0, "end": end,
            "on_boundary": bool(boundary.toPython()) if boundary is not None else False}


def _comparison(ans: Answer, ctx, bill_ids, codes, include_pending: bool = True) -> None:
    """One fact per bill (cited to the provision carrying its final topic) and a grid whose every
    cell is cited to the provision it came from."""
    df = Q.comparison(ctx.graph, bill_ids)
    if not include_pending and not df.empty:
        df = df[(df.kind != "topic") | (df.status == "accepted")]
    ans.table = df
    titles = code_titles(ctx.graph)
    code = lambda v: str(v).rsplit("/", 1)[1]  # noqa: E731
    for bid in bill_ids:
        grp = df[df.billId == bid]
        if grp.empty:
            continue
        label, title = grp.billLabel.iloc[0], grp.title.iloc[0]
        topics = grp[grp.kind == "topic"]
        head = grp.headline.dropna()
        h = code(head.iloc[0]) if not head.empty else ""
        h_rows = topics[topics.value.map(code) == h] if h else topics.iloc[0:0]
        cite = (h_rows if not h_rows.empty else topics if not topics.empty else grp).provId.iloc[0]
        cells = {"final_topic": [{"value": h or "none", "cite": cite}],
                 "topics": [{"value": c, "cite": t.provId.iloc[0]}
                            for c, t in sorted(topics.groupby(topics.value.map(code)), key=lambda kv: kv[0])],
                 "legal_effect": [], "actors": []}
        deontic = grp[grp.kind == "deontic"]
        for force, d in sorted(deontic.groupby("value"), key=lambda kv: -len(kv[1])):
            cells["legal_effect"].append({"value": f"{force} ×{len(d)}", "force": force, "count": len(d),
                                          "cite": d.provId.iloc[0]})
        actors = grp[grp.kind == "actor"].drop_duplicates("value")
        cells["actors"] = [{"value": a.value, "cite": a.provId} for a in actors.head(6).itertuples(index=False)]
        topic_list = ", ".join(sorted(topics.value.map(code).unique())) or "none"
        forces = ", ".join(c["value"] for c in cells["legal_effect"]) or "none"
        ans.citations[cite] = {**_prov_meta(ctx, cite), "kind": "comparison", "title": title, "final_topic": h,
                               "topics": sorted(topics.value.map(code).unique()), "legal_effect": cells["legal_effect"],
                               "fact": f"{label} ({title}): final topic {h or 'none'} {titles.get(h, '')}".rstrip()
                                       + f"; topics {topic_list}; legal-effect cues {forces}."}
        ans.grid.append({"bill": label, "bill_id": bid, "title": title, "cells": cells})
        for cell in (c for cs in cells.values() for c in cs):
            if cell["cite"] not in ans.citations:
                ans.cell_citations.setdefault(cell["cite"], _prov_meta(ctx, cell["cite"]))


def _trend(ans: Answer, ctx, search, sessions, codes, include_pending: bool = True) -> None:
    """One fact per month, cited to one provision of each bill introduced that month."""
    df = Q.trend(ctx.graph, search, sessions, codes, include_pending=include_pending)
    ans.table = df
    for row in df.itertuples(index=False):
        first = {}
        for pair in sorted(str(row.provIds).split()):
            bid, pid = pair.split("|", 1)
            first.setdefault(bid, pid)
        provs = [first[b] for b in sorted(first)]
        labels = [_prov_meta(ctx, p)["bill"] for p in provs]
        ans.citations[provs[0]] = {**_prov_meta(ctx, provs[0]), "kind": "trend", "month": row.month,
                                   "count": int(row.bills), "bills": labels, "cites": provs, "also": provs[1:],
                                   "fact": f"{row.month}: {row.bills} bill(s) introduced with these topics "
                                           f"({', '.join(labels)})."}
        for p in provs[1:]:  # the month's other bills are cited too, so their citations must resolve
            if p not in ans.citations:
                ans.cell_citations.setdefault(p, _prov_meta(ctx, p))
