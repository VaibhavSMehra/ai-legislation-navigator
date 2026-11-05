"""One-line pitches: what each bill does about AI, in one plain sentence a non-lawyer can read,
shown under the bill's title on its card (the record, topics and sections fold into "Details").

  source   the bill's AI sections as the graph holds them (label, heading, text), cut to a budget
           so the prompt fits the chat model's context; no bill file is read.
  model    qwen3:8b, local, with the chat settings (config/llm.yaml "chat"), so the backfill and a
           running app share one loaded model. The pitch names the section labels it rests on.
  checks   kept only when it is one sentence of 6 to 30 words, names at least one of the given
           sections, and states no number the sections don't. Otherwise the bill has no pitch and
           its card shows the tagline from its summary, if any. (Repeating taxonomy wording is fine:
           the taxonomy text isn't confidential.)
  storage  data/processed/pitches.json (local, gitignored): {bill id: {pitch, provisions, model,
           version, input}}. `input` hashes the prompt, so a re-run skips unchanged bills and
           redoes a bill whose sections changed. Written by scripts/backfill_pitches.py.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

from rdflib import RDF, RDFS

from navigator.slice.ontology import NAV

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "data" / "processed" / "pitches.json"
BUDGET = 5000  # characters of section text per prompt (~1,700 tokens; the chat context is 4,096)
PER_SECTION_MIN = 500
# A sentence break: a lowercase word (not "U.S." or "Inc.") ending a sentence before a capital.
SENTENCE_END = re.compile(r"\b[a-z]{2,}[.!?]\s+[A-Z]")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?!\w)")
log = logging.getLogger(__name__)

SYSTEM = "You explain U.S. legislation to non-lawyers. Use only the text given. Answer with JSON that matches the schema."
SCHEMA = {"type": "object", "required": ["pitch", "sections"], "properties": {
    "pitch": {"type": "string"},
    "sections": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string"}}}}


def _norm_label(label: str) -> str:
    """"Sec. 2", "SEC. 2", "Section 2" -> "2" (as llm_tasks does for summaries)."""
    s = re.sub(r"\b(sections?|secs?|divisions?|div)\b\.?", " ", label.lower())
    return re.sub(r"[^a-z0-9()~]", "", s)


def bills(g) -> list[dict]:
    """Every bill with AI sections: {id, bill, title, sections: [{id, label, heading, text}]}."""
    out = []
    for b in g.subjects(RDF.type, NAV.Bill):
        secs = [{"id": str(g.value(p, NAV.nodeId)), "label": str(g.value(p, NAV.sectionLabel) or ""),
                 "heading": str(g.value(p, NAV.heading) or ""), "text": str(g.value(p, NAV.text) or "")}
                for p in g.objects(b, NAV.hasProvision)]
        secs = [s for s in secs if s["text"].strip()]
        if secs:
            secs.sort(key=lambda s: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s["label"])])
            out.append({"id": str(g.value(b, NAV.nodeId)), "bill": str(g.value(b, RDFS.label)),
                        "title": str(g.value(b, NAV.title) or ""), "sections": secs})
    return sorted(out, key=lambda b: b["id"])


def prompt(bill: dict) -> str:
    per = max(PER_SECTION_MIN, BUDGET // len(bill["sections"]))
    parts, used = [], 0
    for s in bill["sections"]:
        if used >= BUDGET:
            break
        text = " ".join(s["text"].split())
        text = text if len(text) <= per else text[:per].rsplit(" ", 1)[0] + " …"
        parts.append(f"[{s['label']}] {s['heading']}\n{text}")
        used += len(text)
    return (f"Bill: {bill['bill']}, {bill['title']}\nIts AI-related sections:\n<<<\n" + "\n\n".join(parts) + "\n>>>\n\n"
            "pitch: one plain-English sentence of 10 to 25 words saying what this bill does about AI and who it "
            "affects, for a reader who has never seen it. Start with a verb (\"Requires ...\", \"Bans ...\", "
            "\"Creates ...\"). No bill number, no legal jargon, nothing the text above doesn't say.\n"
            "sections: the section labels the pitch is based on, exactly as written in the square brackets.")


def input_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def section_named(bill: dict, name: str) -> str | None:
    """The id of the bill's section the model meant by `name`, or None. It may echo the label as
    given ("[Sec. 2] Its heading", "Section 2(a)"), or cite the code section a bill section adds
    ("Sec. 616.001", "11.25 Heading", "8-4-802"): that one is the section whose label, heading or
    text contains the number."""
    m = re.search(r"\[([^\]]+)\]", name)
    name = (m[1] if m else name).split(":")[0]
    labels = {_norm_label(s["label"]): s["id"] for s in bill["sections"]}
    for n in (_norm_label(name), re.sub(r"\(.*", "", _norm_label(name))):  # "2(a)" -> section "2"
        if n in labels:
            return labels[n]
    tok = re.search(r"\d+(?:\W{1,3}\d+)*", name)
    groups = re.findall(r"\d+", tok[0]) if tok else []
    if len(groups) == 1:  # "Sec. 9" for a bill labeled "SECTION 9. IC 27-1-...": the label's own number
        hits = [s["id"] for s in bill["sections"] if re.match(r"\D*(\d+)", s["label"]) and
                re.match(r"\D*(\d+)", s["label"])[1] == groups[0]]
        return hits[0] if len(hits) == 1 else None
    if len(groups) < 2:
        return None
    pat = re.compile(r"(?<![\d.])" + r"\W{1,3}".join(groups) + r"(?!\d)")  # 616.001, 13–321, 8-4-802
    hits = [s["id"] for s in bill["sections"] if pat.search(f"{s['label']} {s['heading']} {s['text']}")]
    return hits[0] if hits else None


def check(bill: dict, data: dict | None, source: str) -> dict | None:
    """{pitch, provisions} when the model's answer passes every check; None otherwise."""
    out = review(bill, data, source)
    return out if "pitch" in out else None


def review(bill: dict, data: dict | None, source: str) -> dict:
    """{pitch, provisions} when every check passes; else {reason, draft} saying which one failed."""
    if not isinstance(data, dict):
        return {"reason": "no answer", "draft": ""}
    text = " ".join(str(data.get("pitch", "")).split()).strip()
    if not text:
        return {"reason": "empty", "draft": ""}
    text = text[0].upper() + text[1:]
    text = text if text[-1] in ".!?" else text + "."
    words = len(text.split())
    if not 6 <= words <= 30:
        return {"reason": f"{words} words", "draft": text}
    if SENTENCE_END.search(text[:-1]):
        return {"reason": "more than one sentence", "draft": text}
    provs = list(dict.fromkeys(p for x in data.get("sections", []) if (p := section_named(bill, str(x)))))
    if not provs:
        return {"reason": f"names no given section ({', '.join(map(str, data.get('sections', [])))[:80]})", "draft": text}
    known = {n.replace(",", "") for n in NUMBER.findall(source)}
    if bad := [n for n in NUMBER.findall(text) if n.replace(",", "") not in known]:
        return {"reason": f"number not in the text ({', '.join(bad)})", "draft": text}
    return {"pitch": text, "provisions": provs}


def load(path: Path = PATH) -> dict[str, dict]:
    """{bill id: {pitch, provisions, ...}} for the bills that have one ({} when not built)."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("pitches unreadable (%s): cards show taglines only", exc)
        return {}
    return {k: v for k, v in data.get("bills", {}).items() if v.get("pitch")}


def save(path: Path, records: dict[str, dict], run: dict) -> None:
    """Atomic: a crash mid-write leaves the previous file, so an overnight run can resume."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"run": run, "bills": records}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
