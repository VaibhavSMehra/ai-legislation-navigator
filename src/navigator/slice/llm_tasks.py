"""Local-model tasks for the slice (Ollama via config/llm.yaml; no external calls).

  extract   actors (with a role) and concepts a provision regulates. Topic codes and deontic
            force are NOT asked for: those come from the existing classifier and TORF-style tags.
  readings  two competing readings (A and B) of an on-boundary provision. Placeholder, not TORF.
  route     parse a user question into {type, subject, codes, concepts, jurisdictions, status, window}
  narrate   write sentences over computed results, each ending in [cite:<node-id>]

Every quote the model returns must be found verbatim in the provision (whitespace and
punctuation tolerant); items whose quote isn't found are dropped. Calls are cached on disk.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from navigator.llm import classify as C
from navigator.llm.cache import DiskCache
from navigator.llm.ollama_client import OllamaClient
from navigator.slice.export import quote_span

ROOT = Path(__file__).resolve().parents[3]
TASK_VERSION = {"extract": "x2", "readings": "r1", "route": "q1", "narrate": "n2"}
SYSTEM = "You analyze U.S. legislation for a legal research team. Use only the text given. Answer with JSON that matches the schema."


class Tasks:
    def __init__(self) -> None:
        cfg = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
        self.ocfg = cfg["ollama"]
        self.client = OllamaClient(self.ocfg, cfg["refuse_model_substrings"])
        self.cache = DiskCache(ROOT / "data" / "cache" / "llm")
        self.model = self.ocfg["model"]

    def check(self) -> dict:
        return self.client.check()

    def _call(self, task: str, key: dict, user: str, schema: dict, max_tokens: int) -> dict | None:
        k = DiskCache.key(task=task, task_version=TASK_VERSION[task], provider="ollama", model=self.model, **key)
        if (hit := self.cache.get(k)) is not None:
            return hit["data"]
        data = None
        for _ in range(2):  # one retry on invalid JSON
            r = self.client.chat_json(SYSTEM, user, schema, max_tokens)
            if r.data is not None:
                data = r.data
                break
        self.cache.put(k, {"data": data, "task": task, "model": self.model, **key})
        return data

    # --- extraction ------------------------------------------------------------------
    def extract(self, bill: dict, sec: dict, matcher) -> dict:
        text = C.trim_section(sec["text"], [(a["start"], a["end"], a["term"]) for a in sec["ai_terms"]], 6000, 800)
        user = (f"Bill: {bill['bill']}, {bill['title']}\nSection {sec['label']} {sec['heading']}:\n<<<\n{text}\n>>>\n\n"
                "actors: the entities this section gives a duty, prohibition, power, or right (at most 6). role: "
                "regulated (must or must not do something), regulator (oversees, enforces, or decides), "
                "beneficiary (receives a right or protection), or other.\n"
                "concepts: the things or activities this section itself governs, in a few words each (at most 6), "
                "named the way this section names them.\n"
                "For every item give quote: 2 to 15 words copied verbatim from the section that name it.")
        schema = {"type": "object", "required": ["actors", "concepts"], "properties": {
            "actors": {"type": "array", "maxItems": 6, "items": {"type": "object", "required": ["name", "role", "quote"],
                       "properties": {"name": {"type": "string"},
                                      "role": {"type": "string", "enum": ["regulated", "regulator", "beneficiary", "other"]},
                                      "quote": {"type": "string"}}}},
            "concepts": {"type": "array", "maxItems": 6, "items": {"type": "object", "required": ["name", "quote"],
                         "properties": {"name": {"type": "string"}, "quote": {"type": "string"}}}}}}
        data = self._call("extract", {"text_sha256": sec["text_sha256"]}, user, schema, 700) or {}
        out = {"provision": sec["id"], "text": sec["text"], "model": self.model, "dropped": 0, "actors": [], "concepts": []}
        bill_text = " ".join(s["text"] for s in bill["sections"])
        for kind in ("actors", "concepts"):
            seen = set()
            for it in data.get(kind, []):
                span = quote_span(it.get("quote", ""), sec["text"])
                if not span or not it.get("name"):
                    out["dropped"] += 1
                    continue
                key = (it["name"].strip().lower(), it.get("role", ""))
                if key in seen:  # the model sometimes repeats an actor
                    continue
                seen.add(key)
                item = {"name": it["name"].strip(), "start": span[0], "end": span[1]}
                if kind == "actors":
                    item["role"] = it.get("role", "other")
                else:  # link to vocabulary concepts only through matches that pass the signal rules
                    hits = matcher.match(f"{it['name']}. {sec['text'][span[0]:span[1]]}", bill_text=bill_text)
                    item["vocab"] = sorted({m.concept_id for m in hits.counted})
                out[kind].append(item)
        return out

    # --- readings -------------------------------------------------------------------
    def readings(self, bill: dict, sec: dict) -> dict:
        text = C.trim_section(sec["text"], [(a["start"], a["end"], a["term"]) for a in sec["ai_terms"]], 6000, 800)
        user = (f"Bill: {bill['bill']}, {bill['title']}\nSection {sec['label']} {sec['heading']}:\n<<<\n{text}\n>>>\n\n"
                f"This section was flagged as open to competing interpretations ({'; '.join(sec['on_boundary_reasons'])}).\n"
                "Give two competing readings, A and B: plausible but different ways a court, an arbitrator, or a "
                "regulated party could read what this section requires, permits, or forbids about AI. Each reading: "
                "one or two plain-language sentences, plus anchor: 5 to 25 words copied verbatim from the section "
                "that the reading turns on. Do not choose between them.")
        schema = {"type": "object", "required": ["readings"], "properties": {"readings": {
            "type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "object", "required": ["label", "text", "anchor"],
            "properties": {"label": {"type": "string", "enum": ["A", "B"]}, "text": {"type": "string"},
                           "anchor": {"type": "string"}}}}}}
        data = self._call("readings", {"text_sha256": sec["text_sha256"]}, user, schema, 600) or {}
        out = {"provision": sec["id"], "text": sec["text"], "model": self.model, "readings": []}
        for k, r in enumerate(data.get("readings", [])[:2]):
            span = quote_span(r.get("anchor", ""), sec["text"])
            out["readings"].append({"label": "AB"[k], "text": r.get("text", "").strip(),
                                    "anchor": r.get("anchor", ""), "start": span[0] if span else None,
                                    "end": span[1] if span else None})
        return out

    # --- routing and narration --------------------------------------------------------
    def route(self, question: str, code_lines: str, request_types: list[str]) -> dict | None:
        user = (f"Question: {question}\n\nTaxonomy codes (code: title):\n{code_lines}\n\n"
                "Parse the question. type: lookup (which bills or provisions address something), comparison (how "
                "named bills differ), or trend (activity over time). subject: the topic in a few words. codes: the "
                "1 to 4 taxonomy codes that best match the subject (empty if none fits). keywords: 1 to 4 short "
                "search phrases for the subject. jurisdictions: places named in the question exactly as written "
                "(e.g. \"federal\", \"states\", \"California\"), or empty if none. bills: bill numbers named, if any. "
                "status: \"enacted\" if the question asks only about laws already passed, else \"any\". window: the "
                "time period named, or empty. missing: the one thing you must ask the user to answer it, or empty.")
        schema = {"type": "object", "required": ["type", "subject", "codes", "keywords", "jurisdictions", "bills",
                                                  "status", "window", "missing"], "properties": {
            "type": {"type": "string", "enum": request_types}, "subject": {"type": "string"},
            "codes": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
            "keywords": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
            "jurisdictions": {"type": "array", "items": {"type": "string"}},
            "bills": {"type": "array", "items": {"type": "string"}},
            "status": {"type": "string", "enum": ["any", "enacted"]}, "window": {"type": "string"},
            "missing": {"type": "string"}}}
        return self._call("route", {"question": question.strip()}, user, schema, 300)

    def narrate(self, question: str, facts: list[dict]) -> list[str]:
        lines = "\n".join(f"- [cite:{f['cite']}] {f['fact']}" for f in facts)
        user = (f"Question: {question}\n\nFacts (already computed; do not add others):\n{lines}\n\n"
                "Write 2 to 6 short sentences answering the question from these facts only. End every sentence "
                "with the [cite:...] tag of the fact it uses, copied exactly. A sentence that names several bills needs "
                "one [cite:...] tag for each bill it names. Mark pending-review labels as pending.")
        schema = {"type": "object", "required": ["sentences"], "properties": {
            "sentences": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"type": "string"}}}}
        data = self._call("narrate", {"question": question.strip(), "facts": lines}, user, schema, 800) or {}
        return data.get("sentences", [])
