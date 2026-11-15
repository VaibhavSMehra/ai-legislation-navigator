"""Conversational routing (CHAT_MODE=conversational): rules read what is exact, the local model
reads the rest of the question into a small plan, and code checks the plan against the graph.

  1. exact()     rules, first and cheap: bill numbers in any format ("H.R. 9715", "HR9715",
                 "SB574 CA", "sb574 california", "California SB 574"), state names and postal
                 codes, explicit dates and time windows, and "can we / is it legal" questions.
  2. model_plan  qwen3:8b (local, via Ollama) fills {intent, topics, jurisdictions, bills, status,
                 since, until}, constrained to a JSON schema, at temperature 0 with a fixed seed,
                 from few-shot examples and the last 3 turns (so "What about Texas?", "Only the
                 enacted ones" and "Tell me more about the second one" work). Plans are cached on
                 disk (data/cache/chat), keyed on the question, the turns and the prompt version.
  3. validate    every field is checked against the graph: bills must exist, places must be
                 states or federal, dates must be real and in order, topics are trimmed of places,
                 "AI" and request words. A field that doesn't validate falls back to the rule
                 router's reading of it (app/router.py); so does the whole plan if the model fails.
  4. to_route    the plan becomes the route dict navigator.slice.answer.ask already runs: the
                 intent picks the answer (bill detail, lookup, comparison, landscape, time window,
                 companions); each topic gets its own subject (topic_routes), searched separately
                 and merged; status (law / pending / vetoed) filters the bills by their latest
                 action; "now" questions split the bills into in force and pending.

Exact matches beat the model: a bill or place the rules found is never dropped for the model's.
No model call outside this machine: the client refuses hosted models (config/llm.yaml).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from app import router
from navigator.slice import timeframe
from navigator.slice.semantic import words

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger(__name__)

INTENTS = ["bill", "lookup", "compare", "landscape", "time", "companions", "out_of_scope"]
STATUSES = ["any", "law", "pending", "vetoed"]
ROUTE_TYPE = {"bill": "bill", "lookup": "lookup", "compare": "comparison", "landscape": "landscape",
              "time": "recent", "companions": "companions", "out_of_scope": "out_of_scope"}
INTENT_OF = {v: k for k, v in ROUTE_TYPE.items()} | {"trend": "landscape"}
TURNS = 3  # earlier turns the model sees

# "Can we use AI to screen applicants?", "Is it legal to...": answered as legal information.
# Also "Can an arbitrator use AI...", "May the parties...", "Are mediators allowed to...": the roles AAA asks about.
ROLES = (r"arbitrators?|mediators?|neutrals?|lawyers?|attorneys?|counsel|judges?|courts?|employers?|companies|"
         r"businesses|parties|people|someone|anyone|users?|providers?|developers?|deployers?|clients?")
# "Must arbitrators disclose...?" asks what the law requires (information), so "must" counts only in the first person.
ADVICE = re.compile(r"\bmust\s+(?:we|i)\b"
                    r"|\b(?:can|could|may|should)\s+(?:we|i|our|my|you|(?:an?|the|our|my)\s+\w+|" + ROLES + r")\b"
                    r"|\bis\s+it\s+(?:legal|lawful|allowed|permitted|ok)\b"
                    r"|\b(?:am\s+i|are\s+we|is\s+(?:an?|the)\s+\w+|are\s+(?:" + ROLES + r"))\s+(?:allowed|permitted|required)\b",
                    re.I)
# "...right now?", "currently", "in force": answered as in force vs pending.
NOW = re.compile(r"\b(?:right now|now|currently|at present|presently|today|in force|in effect|on the books)\b", re.I)
# "When does it take effect?": a question about enacted law (answered with effective dates).
TAKES_EFFECT = re.compile(r"\b(?:takes?|took|taking)\s+effect\b|\beffective\s+dates?\b|\bgo(?:es)?\s+into\s+effect\b", re.I)
# A state bill number: type letters (with optional dots) and a number, e.g. "SB 574", "sb574", "H.B. 149".
STATE_BILL = re.compile(r"(?<![\w.])((?:[A-Za-z]\.?){1,4})\s?(\d{1,5})\b")
NOT_TOPIC = re.compile(r"^(?:ai|a\.i\.|artificial intelligence|ai laws?|ai bills?|laws?|bills?|legislation|"
                       r"regulations?|rules?|states?|federal)$", re.I)

PLAN_SCHEMA = {
    "type": "object", "required": ["intent", "topics", "jurisdictions", "bills", "status", "since", "until"],
    "properties": {
        "intent": {"type": "string", "enum": INTENTS},
        "topics": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
        "jurisdictions": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
        "bills": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
        "status": {"type": "string", "enum": STATUSES},
        "since": {"type": "string"}, "until": {"type": "string"}}}

SYSTEM = """You read questions about U.S. AI legislation (federal bills and state bills) and fill a plan as JSON.

intent:
- bill: one named bill ("Tell me about H.R. 9715", "the second one")
- lookup: which bills or provisions address a subject
- compare: two or more named bills, or two or more places side by side
- landscape: an overview of a subject or a place
- time: activity in a period ("since July 1", "this week")
- companions: House and Senate versions of the same bill
- out_of_scope: not about legislation or AI policy (weather, sports, recipes, coding help)
topics: up to 3 short subject phrases, each one search. Leave out places, bill numbers, the word AI,
  and request words ("look like", "can we", "use", "tell me", "laws"). Empty if no subject.
jurisdictions: places named, as written ("California", "TX", "federal", "states"). Empty if none.
bills: bill numbers named, as written ("H.R. 9715", "CA SB 574").
status: law (enacted, in force, signed), pending (not yet law), vetoed, or any.
since / until: dates as YYYY-MM-DD, or "".
Follow-ups: when the question refers to an earlier turn ("What about Texas?", "only the enacted ones",
"the second one"), carry over what it doesn't change from the latest turn; numbered bills of a turn
are the bills it cited, in order. Exact matches found by rules are correct: keep them.

Examples:
"""

EXAMPLES = [
    ("Which states restrict AI in arbitral decision-making?", [],
     {"intent": "lookup", "topics": ["arbitral decision-making"], "jurisdictions": ["states"], "bills": [], "status": "any"}),
    ("Tell me about California SB 574", [],
     {"intent": "bill", "topics": [], "jurisdictions": ["California"], "bills": ["CA SB 574"], "status": "any"}),
    ("Compare California and Texas AI laws", [],
     {"intent": "compare", "topics": [], "jurisdictions": ["California", "Texas"], "bills": [], "status": "any"}),
    ("What does the landscape of AI in education look like?", [],
     {"intent": "landscape", "topics": ["education"], "jurisdictions": [], "bills": [], "status": "any"}),
    ("Can AI-generated inventions be patented?", [],
     {"intent": "lookup", "topics": ["patents for AI-generated inventions"], "jurisdictions": [], "bills": [], "status": "any"}),
    ("Can we use AI to screen job applicants?", [],
     {"intent": "lookup", "topics": ["screening job applicants"], "jurisdictions": [], "bills": [], "status": "any"}),
    ("What's the weather in Chicago today?", [],
     {"intent": "out_of_scope", "topics": [], "jurisdictions": [], "bills": [], "status": "any"}),
    ("Which California AI bills were vetoed?", [],
     {"intent": "lookup", "topics": [], "jurisdictions": ["California"], "bills": [], "status": "vetoed"}),
    ("What AI laws are in force in Colorado for insurers and lenders?", [],
     {"intent": "lookup", "topics": ["insurance", "lending"], "jurisdictions": ["Colorado"], "bills": [], "status": "law"}),
    ("What AI bills have had action since July 1, 2026?", [],
     {"intent": "time", "topics": [], "jurisdictions": [], "bills": [], "status": "any", "since": "2026-07-01"}),
    ("Compare CA SB 574 and H.R. 9715", [],
     {"intent": "compare", "topics": [], "jurisdictions": [], "bills": ["CA SB 574", "H.R. 9715"], "status": "any"}),
    ("Are there House and Senate versions of the deepfake bills?", [],
     {"intent": "companions", "topics": ["deepfakes"], "jurisdictions": ["federal"], "bills": [], "status": "any"}),
    ("What about Texas?",
     [("What are California's deepfake bills?", {"intent": "lookup", "topics": ["deepfakes"], "jurisdictions": ["California"],
                                                 "status": "any"}, ["CA AB 1018", "CA SB 11"])],
     {"intent": "lookup", "topics": ["deepfakes"], "jurisdictions": ["Texas"], "bills": [], "status": "any"}),
    ("Only the enacted ones",
     [("Which bills limit AI in hiring?", {"intent": "lookup", "topics": ["hiring"], "jurisdictions": [], "status": "any"},
       ["S. 4833", "H.R. 6371", "CA SB 7"])],
     {"intent": "lookup", "topics": ["hiring"], "jurisdictions": [], "bills": [], "status": "law"}),
    ("Tell me more about the second one",
     [("Which bills limit AI in hiring?", {"intent": "lookup", "topics": ["hiring"], "jurisdictions": [], "status": "any"},
       ["S. 4833", "H.R. 6371", "CA SB 7"])],
     {"intent": "bill", "topics": [], "jurisdictions": [], "bills": ["H.R. 6371"], "status": "any"}),
]


@lru_cache(maxsize=None)
def settings() -> dict:
    cfg = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
    chat = dict(cfg.get("chat") or {})
    return {"ollama": {**cfg["ollama"], **{k: v for k, v in chat.items() if k not in ("max_output_tokens", "prompt_version")}},
            "refuse": cfg["refuse_model_substrings"], "max_tokens": (chat.get("max_output_tokens") or {}).get("plan", 200),
            "version": chat.get("prompt_version", "c1")}


# 1. Rules -----------------------------------------------------------------------------------

@dataclass
class Exact:
    bills: list[str] = field(default_factory=list)   # bill ids, in the order named
    places: list[str] = field(default_factory=list)  # as the rule router names them ("california", "states")
    window: timeframe.Window | None = None
    advice: bool = False                              # "can we", "is it legal": add the legal-information note
    now: bool = False                                 # "right now", "currently": in force vs pending
    unknown: list[str] = field(default_factory=list)  # state bill numbers named that no loaded bill has


def _state_index(state) -> dict[tuple[str, str, int], str]:
    """(jurisdiction, type letters, number) -> bill id, for every state bill ("CA SB 574")."""
    idx = getattr(state, "_bill_index", None)
    if idx is None:
        idx = {}
        for b in state.bills:
            m = re.fullmatch(r"([A-Z]{2})\s+(.*?)\s*(\d+)", b.get("bill") or "")
            if m and b["jurisdiction"] != "US-federal":
                idx[(b["jurisdiction"], re.sub(r"[^A-Z]", "", m[2].upper()), int(m[3]))] = b["id"]
        try:
            state._bill_index = idx
        except AttributeError:  # a frozen test double: rebuild each time
            pass
    return idx


def place_codes(places: list[str]) -> list[str]:
    """Jurisdiction codes for place names ("california" -> US-CA); groups like "states" are dropped."""
    names = router.names()
    by = {n.lower(): c for c, n in names["states"].items()}
    by.update({a.lower(): c for c, als in names["aliases"].items() for a in als})
    by.update({c.split("-", 1)[1].lower(): c for c in names["states"]})
    return list(dict.fromkeys(by[p.lower()] for p in places if p.lower() in by))


def exact(question: str, state, today: date | None = None) -> Exact:
    out = Exact()
    r = router.rules()
    out.places = router.jurisdictions_in(question, router.names(), set(r["ambiguous_abbreviations"]))
    labels = [b["bill"] for b in state.bills]
    found = [(question.find(l.split()[-1]), l) for l in router.bills_in(question, labels)]
    by_label = {b["bill"]: b["id"] for b in state.bills}
    ids = [(pos, by_label[l]) for pos, l in found if l in by_label]
    # State numbers written without the state in front ("sb574 california", "SB 574"): the state
    # named elsewhere in the question decides; with none named, a number only one state uses.
    idx, named = _state_index(state), set(place_codes(out.places))
    types = {t for _, t, _ in idx}
    for m in STATE_BILL.finditer(question):
        typ, num = re.sub(r"[^A-Z]", "", m[1].upper()), int(m[2])
        hits = [bid for (jur, t, n), bid in idx.items() if t == typ and n == num and (jur in named or not named)]
        if len(hits) == 1:
            ids.append((m.start(), hits[0]))
        elif (not hits and typ in types and len(typ) >= 2 and m[1][:1].isupper() and typ != "AI"
              and not any(l.split()[-1] == m[2] for _, l in found)):
            # "Texas HB 99999": a bill-number shape no loaded bill has (single letters like "a 5" are skipped)
            out.unknown.append(f"{m[1].upper().replace('.', '')} {m[2]}")
    # A state named in words with the number as the state writes it ("District of Columbia PR 26-0078"):
    # match the label without its two-letter prefix, in the named states only.
    if named:
        for b in state.bills:
            parts = (b.get("bill") or "").split(" ", 1)
            if b["jurisdiction"] in named and len(parts) == 2 and len(parts[0]) == 2 and b["id"] not in {i for _, i in ids}:
                if m := router._bill_pattern(parts[1]).search(question):
                    ids.append((m.start(), b["id"]))
                    out.unknown = [u for u in out.unknown if not parts[1].upper().startswith(u.split()[0])]
    out.bills = list(dict.fromkeys(b for _, b in sorted(ids)))
    out.window = timeframe.parse_window(question, today or getattr(state, "today", None) or date.today())
    out.advice = bool(ADVICE.search(question))
    out.now = bool(NOW.search(question))
    return out


# 2. The model ---------------------------------------------------------------------------------

def _turn_text(t: dict) -> str:
    plan = {k: t.get("plan", {}).get(k) for k in ("intent", "topics", "jurisdictions", "status") if t.get("plan", {}).get(k)}
    bills = "; ".join(f"{k}. {b}" for k, b in enumerate(t.get("bills", [])[:5], 1))
    return f"Earlier: {t['question']!r} -> {json.dumps(plan)}" + (f"; bills cited: {bills}" if bills else "")


def _example_text(q: str, turns, plan: dict) -> str:
    full = {"since": "", "until": "", **plan}
    lines = [_turn_text({"question": tq, "plan": tp, "bills": tb}) for tq, tp, tb in turns]
    return "\n".join(lines + [f"Question: {q!r}", f"Plan: {json.dumps(full)}"])


def system_prompt() -> str:
    return SYSTEM + "\n\n".join(_example_text(*e) for e in EXAMPLES)


def user_prompt(question: str, history: list[dict], ex: Exact, labels: dict[str, str]) -> str:
    lines = [_turn_text(t) for t in history[-TURNS:]]
    hints = []
    if ex.bills:
        hints.append("bills " + ", ".join(labels.get(b, b) for b in ex.bills))
    if ex.places:
        hints.append("places " + ", ".join(ex.places))
    if ex.window:
        hints.append(f"dates {ex.window.start.isoformat()} to {ex.window.end.isoformat()}")
    if hints:
        lines.append("Exact matches found by rules: " + "; ".join(hints))
    return "\n".join(lines + [f"Question: {question!r}", "Plan:"])


class Planner:
    """The local model, its cache and its settings (one per process)."""

    def __init__(self) -> None:
        from navigator.llm.cache import DiskCache
        from navigator.llm.ollama_client import OllamaClient
        s = settings()
        self.client = OllamaClient(s["ollama"], s["refuse"])
        self.cache = DiskCache(ROOT / "data" / "cache" / "chat")
        self.max_tokens, self.version = s["max_tokens"], s["version"]
        self.system = system_prompt()
        self.last_seconds = 0.0

    def plan(self, user: str) -> dict | None:
        from navigator.llm.cache import DiskCache
        k = DiskCache.key(task="plan", version=self.version, model=self.client.model, system=self.system, user=user)
        if (hit := self.cache.get(k)) is not None:
            self.last_seconds = 0.0
            return hit["data"]
        r = self.client.chat_json(self.system, user, PLAN_SCHEMA, self.max_tokens, retries=1)
        self.last_seconds = r.seconds
        log.info("plan: %.1fs, %d prompt + %d output tokens: %s", r.seconds, r.prompt_tokens, r.output_tokens, r.raw[:500])
        if isinstance(r.data, dict):
            self.cache.put(k, {"data": r.data, "user": user})
        return r.data if isinstance(r.data, dict) else None

    def warm(self) -> None:
        """Load the model and its fixed prompt prefix, so the first question doesn't wait for either."""
        self.client.chat_json(self.system, "Question: 'warm up'\nPlan:", PLAN_SCHEMA, 40, retries=0)


_planner: Planner | None = None


def planner() -> Planner:
    global _planner
    if _planner is None:
        _planner = Planner()
    return _planner


def warm() -> None:
    try:
        planner().warm()
        log.info("chat model warmed (%s)", settings()["ollama"]["model"])
    except Exception as exc:  # noqa: BLE001 - the app still answers: plans fall back to the rule router
        log.warning("chat model warm-up failed (%s); plans will fall back to the rule router", exc)


# 3. Validation ---------------------------------------------------------------------------------

def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s).strip()[:10]) if s else None
    except ValueError:
        return None


def validate(plan: dict | None, state, ex: Exact, today: date) -> dict:
    """The plan's fields that hold up against the graph; a missing key means "use the rules"."""
    if not isinstance(plan, dict):
        return {}
    out: dict = {}
    if plan.get("intent") in INTENTS:
        out["intent"] = plan["intent"]
    if isinstance(plan.get("topics"), list):
        topics = []
        for t in plan["topics"][:3]:
            t = re.sub(r"\s+", " ", str(t)).strip(" .?!")
            if t and not NOT_TOPIC.match(t) and len(t.split()) <= 8:
                topics.append(t)
        out["topics"] = list(dict.fromkeys(topics))
    if isinstance(plan.get("jurisdictions"), list):
        r = router.rules()
        ok = []
        for j in plan["jurisdictions"]:
            j = str(j).strip()
            # The rule router's own reading of the name, so model and rules name places the same way.
            ok += router.jurisdictions_in(j if len(j) > 2 else j.upper(), router.names(), set())
        out["jurisdictions"] = list(dict.fromkeys(ok))
    if isinstance(plan.get("bills"), list):
        ids = []
        for b in plan["bills"][:4]:
            sub = exact(str(b), state, today)
            if len(sub.bills) == 1:
                ids.append(sub.bills[0])
            elif m := STATE_BILL.fullmatch(str(b).strip()):  # "SB 574" with the state given by the places
                sub = exact(f"{b} {' '.join(out.get('jurisdictions') or ex.places)}", state, today)
                ids += sub.bills[:1]
        out["bills"] = list(dict.fromkeys(ids))
    if plan.get("status") in STATUSES:
        out["status"] = plan["status"]
    since, until = _date(plan.get("since")), _date(plan.get("until"))
    if since and since <= today and (until is None or since <= until):
        out["since"], out["until"] = since, min(until or today, today)
    return out


# 4. The route ----------------------------------------------------------------------------------

def _subject(text: str, question: str, state, kind: str, place_compare: bool) -> dict:
    """Codes, keywords and semantic topics for the plan's topics, the way the rule router reads a subject."""
    r = router.rules()
    codes = list(dict.fromkeys(router.CODE.findall(question)))
    subject_words = []
    for rule in r["subjects"]:
        if hit := router._has_any(text, rule["words"]):
            subject_words += hit
            codes += [c for c in rule["codes"] if c not in codes]
    for rule in r.get("expand", []):
        if router._has_any(text, rule["words"]) and rule["add"] not in text.split():
            text = f"{text} {rule['add']}".strip()
    keywords = sorted({m.text for m in state.matcher._raw(text) if m.relation != "Same as"}) if text else []
    out = {"subject": " ".join(subject_words + keywords) or text, "subject_text": text, "codes": codes,
           "keywords": keywords, "topics": []}
    sem = getattr(state, "semantic", None)
    if sem is not None and text and not codes and (kind not in ("comparison", "bill", "companions") or place_compare):
        top = sem.topics_for(text)
        out["topics"] = [{"code": c, "score": round(s, 3)} for c, s in top]
        if top and top[0][1] >= sem.t.topic_strong:
            out["codes"] = [c for c, s in top if s >= top[0][1] - sem.t.topic_margin][:3]
    return out


def to_route(question: str, state, history: list[dict] | None = None, plan: dict | None = None,
             today: date | None = None) -> dict:
    """The route answer.ask runs: the rule router's reading, with each field the plan validates."""
    today = today or getattr(state, "today", None) or date.today()
    base = router.route(question, state)
    ex = exact(question, state, today)
    v = validate(plan, state, ex, today)
    labels = {b["id"]: b["bill"] for b in state.bills}
    intent = v.get("intent") or INTENT_OF.get(base["type"], "lookup")
    bills = list(dict.fromkeys(ex.bills + v.get("bills", []))) or _bill_ids(base["bills"], state)
    places = ex.places or v.get("jurisdictions") or base["jurisdictions"]
    status = v.get("status") or ("law" if base["status"] == "enacted" else "any")
    if ex.now and status == "law":  # "laws that apply right now": the in force / pending split, not a filter
        status = "any"
    if status == "any" and TAKES_EFFECT.search(question):  # "When does Texas's AI law take effect?"
        status = "law"
    window = ex.window
    if window is None and v.get("since"):
        s, u = v["since"], v["until"]
        name = f"since {timeframe.short(s)}" if u == today else f"between {timeframe.short(s)} and {timeframe.short(u)}"
        window = timeframe.Window(s, u, name, "")
    if window is None and base["window"]:
        w = base["window"]
        window = timeframe.Window(date.fromisoformat(w["start"]), date.fromisoformat(w["end"]), w["label"], "")
    # Plans that can't run as stated, read the closest way that can:
    if intent == "bill" and not bills:
        intent = "lookup"
    if intent == "compare" and len(bills) < 2 and len(place_codes(places)) < 2:
        intent = "bill" if len(bills) == 1 else "lookup"
    if intent == "lookup" and len(bills) == 1 and not v.get("topics"):
        intent = "bill"
    topics = v["topics"] if "topics" in v else None
    kind = ROUTE_TYPE[intent]
    place_compare = kind == "comparison" and not bills and len(place_codes(places)) >= 2
    bill_labels = [labels[b] for b in bills if b in labels]
    out = {**base, "type": kind, "jurisdictions": places, "bills": bill_labels, "unknown_bills": base["unknown_bills"],
           "status": "enacted" if status == "law" else "any", "status_wanted": status,
           "window": window.as_dict() if window else "", "missing": "", "choices": [],
           "compare_places": place_compare, "advice": ex.advice, "now": ex.now and kind != "recent",
           "plan": {"intent": intent, "topics": topics if topics is not None else [], "jurisdictions": places,
                    "bills": bill_labels, "status": status,
                    "since": window.start.isoformat() if window else "", "until": window.end.isoformat() if window else ""},
           "plan_source": "model" if v else "rules"}
    if topics is not None:  # the model's topics replace the rules' subject words ("look like", "can we", "use")
        joined = " ; ".join(topics)
        text = router.subject_text(joined, places, bill_labels)
        out.update(_subject(text, question, state, kind, place_compare))
        out["subject_shown"] = ", ".join(topics)
        out["topic_list"] = topics
        if len(topics) > 1:  # one search per topic, merged by answer.ask
            out["topic_routes"] = [{**_subject(router.subject_text(t, places, bill_labels), question, state, kind,
                                               place_compare), "subject_shown": t} for t in topics]
    if kind == "out_of_scope":
        out.update(codes=[], keywords=[], topics=[], subject="", subject_text="", bills=[], jurisdictions=[])
        return out
    unknown = list(dict.fromkeys(base["unknown_bills"] + ex.unknown))
    if unknown and not bills and not topics and kind in ("bill", "lookup", "landscape"):
        # A bill named that isn't loaded: say so plainly instead of answering about something else.
        codes_named = place_codes(places)
        where = ", ".join(router.names()["states"].get(c, c).title() for c in codes_named if c != "US-federal")
        loaded = [b for b in state.bills if b["jurisdiction"] in codes_named] or list(state.bills)
        example = loaded[0]["bill"] if loaded else ""
        name = ", ".join((where + " " if where else "") + u for u in unknown)
        out.update(unknown_bills=unknown, choices=[], missing=(
            f"{name} isn't among the {len(loaded)} loaded bills{' for ' + where if where else ''}. "
            "Ask about a topic instead" + (f", or a loaded bill such as {example}." if example else ".")))
        return out
    has_subject = bool(out["codes"] or out["keywords"] or out["subject_text"])
    if kind in ("lookup", "landscape") and not has_subject:
        # No subject: everything loaded for the places named (or everywhere), never a topic menu.
        out.update(type="landscape", overall=True)
        out["plan"]["intent"] = "landscape"
    else:
        out["overall"] = kind == "landscape" and base.get("overall", False)
    return out


def _bill_ids(labels: list[str], state) -> list[str]:
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    by = {norm(b["bill"]): b["id"] for b in state.bills}
    return [by[norm(l)] for l in labels if norm(l) in by]


def route(question: str, state, history: list[dict] | None = None) -> dict:
    """Rules, then the model's plan, validated; the rule router alone if the model can't be reached."""
    history = list(history or [])[-TURNS:]
    today = getattr(state, "today", None) or date.today()
    ex = exact(question, state, today)
    labels = {b["id"]: b["bill"] for b in state.bills}
    plan = None
    try:
        plan = planner().plan(user_prompt(question, history, ex, labels))
    except Exception as exc:  # noqa: BLE001 - OllamaError, a connection failure: the rules answer instead
        log.warning("model plan failed (%s); using the rule router", exc)
    return to_route(question, state, history, plan, today)
