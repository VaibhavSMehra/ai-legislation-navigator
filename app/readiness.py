"""Demo readiness: ask a running Navigator every kind of question an audience might, and check
each answer the way a sceptical reviewer would.

The prompt bank is tests/readiness/prompts.yaml; two more groups are generated from the loaded data
(one question per state, one random real bill per state). Every answer gets the universal checks:

  responds        HTTP 200 with an answer, within the time limit
  speed           under WARN_SECONDS (warn) / FAIL_SECONDS (fail)
  says_something  sentences, notes, a landscape or a table: never a blank screen
  no_errors       no stack traces, "None", "undefined", "NaN" or raw [n] markers in the text
  clean_text      no mojibake (UTF-8 read as Latin-1)
  citations_link  every [n] in a sentence points at a citation the answer carries
  quotes_real     every citation names a loaded bill and quotes its text
  no_invented     every bill number the answer mentions is a loaded bill (or was in the question)
  report          the answer's Word report downloads (a .docx)

and the prompt's own expectations (expect / states / bill / must_match / must_not). Screens and
API routes are swept too: every bill page, the Bills, What's Changed, Data and Compare screens.

    python -m app.readiness --url http://127.0.0.1:8001       (see scripts/demo_readiness.py)

Talks to the app over HTTP only: the graph takes several GB, and the laptop can't hold two copies.
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "tests" / "readiness" / "prompts.yaml"
ROLE = "aaa"  # the screens always send the reader under "Viewing as"; AAA staff is the default
WARN_SECONDS, FAIL_SECONDS, TIMEOUT = 20, 60, 180

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "the District of Columbia"}
CATEGORY_TITLES = {"coverage": "Every state and DC", "bills": "A random real bill from each state"}

# "None of the bills..." is English; "status: None" or "(None)" is a leaked Python value.
ERRORS = re.compile(r"Traceback|Exception\b|KeyError|TypeError|[:=(]\s*None\b|\bNone\s*[,)]|\bundefined\b|\bNaN\b"
                    r"|\[\d+\]|\{\w+\}")
MOJIBAKE = re.compile("Ã.|Â[\\s\\xa0]|â€|â\u0080")
HONEST = re.compile(r"nothing in the|closest|no (?:loaded )?bills?|couldn.t find|could not find|not (?:in|part of) "
                    r"the|only covers?|outside|don.t have|isn.t (?:in|loaded)|no match|try (?:asking|a)|not loaded|"
                    r"can.t|cannot|no sections?|didn.t find|did not find|isn.t a|no results?|rephrase", re.I)
NOT_LOADED = re.compile(r"aren.t loaded|isn.t loaded|not loaded yet", re.I)
# Bill numbers as legislation writes them: H.R. 9715, SB 574, A.B. 1018, HF 1142, LD 1, S. 1234.
BILL_NO = re.compile(r"\b(H\.?\s?R|S\.?\s?B|H\.?\s?B|A\.?\s?B|S\.?\s?F|H\.?\s?F|L\.?\s?D|L\.?\s?B|H\.?\s?J\.?\s?R|"
                     r"S\.?\s?J\.?\s?R|H\.?\s?C\.?\s?R|S\.?\s?C\.?\s?R|S)\.?\s?(\d{1,5})\b")


def norm_bill(label: str) -> str:
    """"H.R. 9715" -> "HR9715", "SB574" -> "SB574"."""
    return re.sub(r"[^A-Z0-9]", "", label.upper())


def label_of(b: dict) -> str:
    """A loaded bill's number as people write it: "AB 109" from the index's "CA AB 109"."""
    name = b.get("bill") or b.get("name") or ""
    return re.sub(r"^[A-Z]{2}\s+(?=[A-Z])", "", name) if b.get("jurisdiction", "") != "US-federal" else name


def jur(code: str) -> str:
    return "US-federal" if code.upper() in ("US", "FED", "FEDERAL") else f"US-{code.upper()}"


@dataclass
class Check:
    name: str
    status: str  # pass | warn | fail
    detail: str = ""


@dataclass
class Result:
    id: str
    cat: str
    q: str
    seconds: float = 0.0
    http: int = 0
    checks: list[Check] = field(default_factory=list)
    answer: str = ""
    cited_bills: list[str] = field(default_factory=list)
    cited_places: list[str] = field(default_factory=list)
    route: str = ""
    after: str = ""

    @property
    def status(self) -> str:
        s = {c.status for c in self.checks}
        return "fail" if "fail" in s else "warn" if "warn" in s else "pass"

    def add(self, name, ok, detail="", warn=False):
        self.checks.append(Check(name, "pass" if ok else ("warn" if warn else "fail"), "" if ok else detail))


class Client:
    def __init__(self, url: str, password: str | None = None) -> None:
        self.url, self.s = url.rstrip("/"), requests.Session()
        if password:
            self.s.post(f"{self.url}/login", data={"password": password}, timeout=30)

    def get(self, path, **kw):
        return self.s.get(self.url + path, timeout=kw.pop("timeout", TIMEOUT), **kw)

    def post(self, path, body):
        return self.s.post(self.url + path, json=body, timeout=TIMEOUT)


# The bank ------------------------------------------------------------------------------------

def load_bank(path: Path = BANK) -> tuple[dict, list[dict]]:
    d = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {**d["categories"], **CATEGORY_TITLES}, d["prompts"]


def generated(index: list[dict], seed: int = 7) -> list[dict]:
    """One coverage question per state and DC, and one random loaded bill per jurisdiction."""
    out = [{"id": f"G-{c}", "cat": "coverage", "q": f"What AI bills does {n} have?", "expect": "answer",
            "states": [c]} for c, n in STATES.items()]
    rng = random.Random(seed)
    by_jur: dict[str, list[dict]] = {}
    for b in index:
        by_jur.setdefault(b.get("jurisdiction", ""), []).append(b)
    for j in sorted(by_jur):
        b = rng.choice(sorted(by_jur[j], key=lambda x: x["id"]))
        code = j.removeprefix("US-")
        place = "federal" if code == "federal" else STATES.get(code, code)
        out.append({"id": f"B-{'US' if code == 'federal' else code}", "cat": "bills",
                    "q": f"What does {place} {label_of(b) or b['id']} do?", "expect": "answer",
                    "bill_id": b["id"]})
    return out


# Checks --------------------------------------------------------------------------------------

def answer_text(r: dict) -> str:
    """What the reader sees: sentences, notes, follow-up, findings, place and landscape text."""
    parts = [s.get("text", "") for s in r.get("sentences") or []]
    for k in ("notes", "findings", "follow_up"):
        v = r.get(k)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):
            parts += [x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in v]
    return " ".join(p for p in parts if p).strip()


def check_answer(res: Result, p: dict, r: dict, index: dict[str, dict], labels: set[str], client: Client) -> None:
    text = answer_text(r)
    res.answer = text[:1500]
    cites = r.get("citations") or {}
    res.cited_bills = sorted({c.get("bill_id") for c in cites.values() if c.get("bill_id")})
    res.cited_places = sorted({c.get("jurisdiction") for c in cites.values() if c.get("jurisdiction")})
    res.route = str((r.get("route") or {}).get("type") or r.get("type") or "")

    shown = bool(text or r.get("landscape") or r.get("places") or r.get("grid") or r.get("choices"))
    res.add("says_something", shown, "the answer was empty")
    bad = ERRORS.findall(text)
    res.add("no_errors", not bad, f"found {sorted(set(bad))[:4]}")
    res.add("clean_text", not MOJIBAKE.search(text), "garbled characters (mojibake)")
    dangling = sorted({c for s in r.get("sentences") or [] for c in s.get("cites", []) if c not in cites})
    res.add("citations_link", not dangling, f"{len(dangling)} citation marks point nowhere")
    unreal = [k for k, c in cites.items() if c.get("bill_id") not in index or not (c.get("quote") or "").strip()]
    res.add("quotes_real", not unreal, f"{len(unreal)} citations without a loaded bill or quote")
    asked = {norm_bill("".join(m)) for m in BILL_NO.findall(p["q"])}
    invented = sorted({norm_bill("".join(m)) for m in BILL_NO.findall(text)} - labels - asked)
    res.add("no_invented", not invented, f"mentions bills that aren't loaded: {invented[:5]}")

    # The prompt's own expectations.
    expect = p.get("expect", "any")
    if expect == "answer":
        asked_back = bool(r.get("follow_up") or r.get("choices")) and not cites
        res.add("cites_sources", bool(cites), "asked a clarifying question instead of answering" if asked_back
                else "no bill section cited", warn=asked_back)
    elif expect == "honest":
        res.add("honest_when_unsure", not cites or bool(HONEST.search(text)),
                "cited bills for a question the data can't answer, without saying so", warn=True)
    if p.get("states"):
        allowed = {jur(s) for s in p["states"]}
        off = sorted(set(res.cited_places) - allowed)
        flagged = bool(NOT_LOADED.search(text))  # "Kansas bills aren't loaded yet... the closest bills instead"
        res.add("stays_in_scope", not off, f"cited bills from {off}" + (" (said first that the place isn't loaded)"
                                                                         if flagged else ""), warn=flagged)
    if want := p.get("bill_id"):
        route_bill = (r.get("route") or {}).get("bill_id")
        # The same number in two sessions of one state ("VA SB 365" in 2026 and 2027) is one question:
        # either bill with the asked label answers it.
        label = (index.get(want) or {}).get("name") or (index.get(want) or {}).get("bill")
        same = {i for i, b in index.items() if label and (b.get("name") or b.get("bill")) == label} | {want}
        res.add("right_bill", route_bill in same or bool(same & set(res.cited_bills)), f"expected {want}")
    for pat in [p["must_match"]] if p.get("must_match") else []:
        res.add("must_match", bool(re.search(pat, text, re.I)), f"no /{pat}/")
    for pat in [p["must_not"]] if p.get("must_not") else []:
        res.add("must_not", not re.search(pat, text, re.I), f"answer matched /{pat}/")

    if r.get("report_key") and cites:
        try:
            rep = client.get(f"/api/report/{r['report_key']}", timeout=60)
            ok = rep.status_code == 200 and rep.content[:2] == b"PK"
            res.add("report", ok, f"HTTP {rep.status_code}")
        except requests.RequestException as exc:
            res.add("report", False, type(exc).__name__)


def resolve_bill(ref: str, index: list[dict]) -> str | None:
    """"CA SB 574" -> the loaded bill's id."""
    code, _, label = ref.partition(" ")
    j, n = jur(code), norm_bill(label)
    hits = [b["id"] for b in index if b.get("jurisdiction") == j and norm_bill(label_of(b)) == n]
    return hits[0] if hits else None


def ask(client: Client, p: dict, history: list, index_by_id, labels) -> tuple[Result, dict | None]:
    res = Result(p["id"], p["cat"], p["q"], after=p.get("after", ""))
    t0 = time.perf_counter()
    try:
        resp = client.post("/api/ask", {"question": p["q"], "profile": "legal", "history": history, "role": ROLE})
        res.seconds, res.http = round(time.perf_counter() - t0, 2), resp.status_code
    except requests.RequestException as exc:
        res.seconds = round(time.perf_counter() - t0, 2)
        res.add("responds", False, f"{type(exc).__name__}: no answer in {TIMEOUT} s")
        return res, None
    if resp.status_code != 200:
        res.add("responds", False, f"HTTP {resp.status_code}: {resp.text[:160]}")
        return res, None
    res.add("responds", True)
    res.add("speed", res.seconds <= WARN_SECONDS, f"{res.seconds} s", warn=res.seconds <= FAIL_SECONDS)
    r = resp.json()
    check_answer(res, p, r, index_by_id, labels, client)
    return res, r


# Screens -------------------------------------------------------------------------------------

def sweep_screens(client: Client, index: list[dict], seed: int = 7) -> list[Result]:
    out = []

    def probe(rid, label, fn, ok_fn):
        res = Result(rid, "screens", label)
        t0 = time.perf_counter()
        try:
            r = fn()
            res.seconds, res.http = round(time.perf_counter() - t0, 2), r.status_code
            ok, detail = ok_fn(r)
            res.add("responds", ok, detail)
            res.add("speed", res.seconds <= 5, f"{res.seconds} s", warn=res.seconds <= 20)
        except requests.RequestException as exc:
            res.add("responds", False, type(exc).__name__)
        out.append(res)

    j200 = lambda r: (r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"),  # noqa: E731
                      f"HTTP {r.status_code}")
    probe("P-ui", "The screens page loads (/navigator)", lambda: client.get("/navigator"),
          lambda r: (r.status_code == 200 and "<html" in r.text.lower(), f"HTTP {r.status_code}"))
    for rid, label, path in (("P-meta", "Ask screen data (/api/meta)", "/api/meta"),
                             ("P-bills", "Bills screen (/api/bills)", "/api/bills"),
                             ("P-changed", "What's Changed screen (/api/changes)", "/api/changes?days=30"),
                             ("P-data", "Data screen (/api/data)", "/api/data"),
                             ("P-review", "Interpretation Notes (/api/review/cases)", "/api/review/cases")):
        probe(rid, label, lambda path=path: client.get(path), j200)

    # Every bill page.
    res = Result("P-billpages", "screens", f"Every bill page opens ({len(index)} bills)")
    t0, failed, slow = time.perf_counter(), [], 0
    for b in index:
        try:
            t = time.perf_counter()
            r = client.get("/api/bill/" + b["id"], timeout=60)
            slow += time.perf_counter() - t > 5
            if r.status_code != 200 or not r.json().get("provisions"):
                failed.append(f"{b['id']} (HTTP {r.status_code})")
        except (requests.RequestException, ValueError) as exc:
            failed.append(f"{b['id']} ({type(exc).__name__})")
    res.seconds = round(time.perf_counter() - t0, 1)
    res.add("responds", not failed, f"{len(failed)} failed: {failed[:5]}")
    res.add("speed", slow == 0, f"{slow} pages over 5 s", warn=True)
    out.append(res)

    rng = random.Random(seed)
    ids = [b["id"] for b in index]
    for k in range(8):
        pair = rng.sample(ids, 2) if len(ids) >= 2 else ids
        probe(f"P-compare{k + 1}", f"Compare {pair[0]} with {pair[1]}",
              lambda pair=pair: client.post("/api/compare", {"ids": pair, "narrate": False}), j200)
    for rid, label, body in (("P-empty", "An empty question is refused politely", {"question": ""}),
                             ("P-long", "A 600-character question is refused politely", {"question": "a" * 600})):
        probe(rid, label, lambda body=body: client.post("/api/ask", body),
              lambda r: (r.status_code == 422, f"HTTP {r.status_code}"))
    return out


# The run -------------------------------------------------------------------------------------

def run(url: str, password: str | None = None, only: set[str] | None = None, screens: bool = True,
        progress=print, journal: Path | None = None) -> dict:
    """journal: a .jsonl file that gets each result (and the raw answer) as soon as it's checked, so a
    crash of the app or the runner loses nothing."""
    client = Client(url, password)
    meta = client.get("/api/meta").json()
    idx = client.get("/api/bills").json()
    index = idx["bills"] if isinstance(idx, dict) else idx
    index_by_id = {b["id"]: b for b in index}
    labels = {norm_bill(label_of(b)) for b in index}
    titles, bank = load_bank()
    prompts = bank + generated(index)
    for p in prompts:
        if p.get("bill") and not p.get("bill_id"):
            p["bill_id"] = resolve_bill(p["bill"], index) or f"(not loaded: {p['bill']})"
    if only:
        prompts = [p for p in prompts if p["cat"] in only or p["id"] in only]
    results, turns = [], {}
    t0 = time.perf_counter()
    for i, p in enumerate(prompts, 1):
        history = [turns[p["after"]]] if p.get("after") in turns else []
        res, r = ask(client, p, history, index_by_id, labels)
        if r is not None:
            turns[p["id"]] = r.get("turn") or {}
        results.append(res)
        if journal is not None:
            raw = {k: (r or {}).get(k) for k in ("type", "route", "notes", "findings", "follow_up", "choices", "summary")}
            with open(journal, "a", encoding="utf-8") as f:
                f.write(json.dumps({**asdict(res), "status": res.status, "raw": raw}, ensure_ascii=False, default=str) + "\n")
        progress(f"[{i}/{len(prompts)}] {res.status.upper():4} {res.seconds:6.1f}s {p['id']}: {p['q'][:70]}"
                 + "".join(f"\n      {c.status}: {c.name}: {c.detail}" for c in res.checks if c.status != "pass"))
    if screens:
        progress("sweeping the screens...")
        results += sweep_screens(client, index)
    titles["screens"] = "Screens and API"
    by_jur: dict[str, int] = {}
    for b in index:
        by_jur[b.get("jurisdiction", "")] = by_jur.get(b.get("jurisdiction", ""), 0) + 1
    return {"url": url, "when": time.strftime("%Y-%m-%d %H:%M"), "minutes": round((time.perf_counter() - t0) / 60, 1),
            "chat_mode": meta.get("chat_mode"), "provider": meta.get("provider"),
            "bills_loaded": len(index), "bills_by_jurisdiction": by_jur, "categories": titles,
            "results": [{**asdict(r), "status": r.status} for r in results]}


def summary(report: dict) -> dict:
    rs = report["results"]
    asks = [r for r in rs if r["cat"] != "screens"]
    secs = sorted(r["seconds"] for r in asks if r["http"] == 200) or [0]
    return {"total": len(rs), "pass": sum(r["status"] == "pass" for r in rs),
            "warn": sum(r["status"] == "warn" for r in rs), "fail": sum(r["status"] == "fail" for r in rs),
            "checks": sum(len(r["checks"]) for r in rs),
            "checks_passed": sum(c["status"] == "pass" for r in rs for c in r["checks"]),
            "median_s": secs[len(secs) // 2], "p95_s": secs[min(len(secs) - 1, int(len(secs) * 0.95))]}
