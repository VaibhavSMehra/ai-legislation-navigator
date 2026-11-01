"""Stream processing: screen a fetched bill, keep only its AI sections, and queue them.

For each fetched record:
  1. provisions: the federal source's parsed provisions; otherwise one per section (LegiScan)
  2. screen with the unit rules (navigator.tagging.units, the same rules as build_units; the
     tier is computed, so step 7 applies to core AI bills) -> the AI sections
  3. compare each AI section with the bill's previous processed record, by section ID:
       new        not in the previous record
       unchanged  same text_sha256: keeps its labels and extraction, no model call
       changed    new text: re-queued, flagged with previous_sha256 (for alerts later)
  4. queue new and changed sections (state.queue, keyed by section ID). One whose labels and
     extraction are already in the model cache is labeled now, with no model call, and marked
     done; the rest stay pending for the worker.
  5. save the processed record: AI sections only, provisions dropped. A new text version shows
     up as a new version_id (and in `versions`); the graph gives each its own BillVersion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from navigator.llm.runner import CacheMiss
from navigator.parse.provisions import Provision
from navigator.pipeline.state import State, utc_now
from navigator.pipeline.store import RecordStore
from navigator.slice import export as ex
from navigator.tagging.units import UnitRules

DEFINITIONS = re.compile(r"(?i)\b(as used in this|definitions?\b)")


def provisions_of(rec: dict) -> list[Provision]:
    """The record's provisions: the source's (federal) or one per section (state text)."""
    if rec.get("provisions"):
        return [Provision(**p) for p in rec["provisions"]]
    out, seen = [], set()
    for s in rec["sections"]:
        label = s["label"] if s["label"] not in seen else f"{s['label']}~{s['section_index']}"
        seen.add(label)
        out.append(Provision(label=label, heading=s.get("heading", ""), subheading="", text=s["text"], kind="section",
                             definitions=bool(DEFINITIONS.search(s["text"][:300])), section=label, body=s["text"]))
    return out


def unit_of(rec: dict, sec: dict) -> dict:
    """What the classifier needs about one AI section, including its prompt context (bill title,
    definitions), so classifications running in parallel never share one."""
    u = {"unit_id": sec["unit_id"], "bill": rec["bill"], "package_id": rec.get("package_id") or rec["version_id"],
         "section": sec["label"], "section_index": sec["section_index"], "heading": sec["heading"],
         "text": sec["text"], "text_sha256": sec["text_sha256"], "ai_spans": sec["ai_spans"],
         "defined_terms_used": sec["defined_terms_used"]}
    u["_context"] = context_of(rec)(u)
    return u


def unit_context(u: dict) -> dict:
    """The classifier's `context` callable for pipeline units."""
    return u["_context"]


def context_of(rec: dict):
    """The classifier's context for a unit: bill title, and excerpts of the definitions it uses."""
    def context(u: dict) -> dict:
        lines = [f"- {d['term']}: {d['definition_excerpt']}" for d in
                 sorted(u["defined_terms_used"], key=lambda d: not d["ai_defined"]) if d.get("definition_excerpt")]
        return {"bill_title": rec["title"], "definitions": "\n".join(lines)[:1500]}
    return context


def apply_result(sec: dict, s1: dict, labels: list[dict], extraction: dict | None) -> None:
    """Write a classification into a processed section (labels, qualifies, boundary flags)."""
    sec["labels"] = ex.label_rows(labels, sec["text"])
    sec["classified"] = True
    sec["qualifies"], sec["clusters"] = s1["qualifies"], s1.get("final_clusters", s1["clusters"])
    sec["extraction"] = extraction
    reasons = [r for r in sec["on_boundary_reasons"] if r != "label in review queue"]
    if any(l["status"] == "review" for l in sec["labels"]):
        reasons.append("label in review queue")
    sec["on_boundary_reasons"], sec["on_boundary"] = reasons, bool(reasons)


@dataclass
class Processed:
    bill_key: str
    ai_sections: int = 0
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    removed: int = 0
    from_cache: int = 0
    queued: int = 0
    new_version: bool = False
    changed_sections: list[str] = field(default_factory=list)


class Processor:
    """`classifier` and `tasks` (optional) are cache-only: they label from the model cache or
    raise CacheMiss, never reaching the model here."""

    def __init__(self, state: State, store: RecordStore, rules: UnitRules | None = None, classifier=None,
                 tasks=None, matcher=None, exclude_state_sections: tuple[str, ...] = ("Preamble",)) -> None:
        self.state, self.store = state, store
        self.exclude_state_sections = set(exclude_state_sections)
        self.rules = rules or UnitRules()
        self.classifier, self.tasks, self.matcher = classifier, tasks, matcher

    def process(self, rec: dict) -> tuple[dict, Processed]:
        out = Processed(rec["id"])
        scr = self.rules.screen(provisions_of(rec), tier_hint="auto", title=rec.get("title", ""))
        prev = self.store.load(rec["id"])
        prev_secs = {s["id"]: s for s in (prev or {}).get("sections", [])}
        out.new_version = bool(prev) and prev.get("version_id") != rec["version_id"]
        by_index = {s["section_index"]: s for s in rec["sections"]}
        sections = []
        state_bill = rec["jurisdiction"] != "US-federal"
        for idx in sorted(scr.final):
            src_sec = by_index[idx]
            if state_bill and src_sec["label"] in self.exclude_state_sections:
                continue  # e.g. a state bill's title and digest: a summary of the bill, not law
            u = {"unit_id": src_sec["id"], "bill": rec["bill"], "package_id": rec.get("package_id") or rec["version_id"],
                 **scr.unit_fields(idx)}
            before = prev_secs.get(src_sec["id"])
            change = "new" if before is None else ("unchanged" if before["text_sha256"] == u["text_sha256"] else "changed")
            sec = ex.section_record(scr.sections[idx], u, before["labels"] if change == "unchanged" and before.get("classified") else None,
                                    src_sec["id"], src_sec.get("source_ref", ""), self.rules.f_final, self.rules.lex, scr.defined)
            sec.update(ai_spans=u["ai_spans"], change=change, qualifies=None, clusters=[], extraction=None,
                       **({"ghost_ai": u["ghost_ai"]} if "ghost_ai" in u else {}))
            if change == "changed":
                sec["previous_sha256"] = before["text_sha256"]
                out.changed_sections.append(src_sec["id"])
            setattr(out, change, getattr(out, change) + 1)
            if change == "unchanged" and before.get("classified"):
                sec.update(qualifies=before.get("qualifies"), clusters=before.get("clusters", []),
                           extraction=before.get("extraction"))
                self.state.enqueue(sec["unit_id"], rec["id"], sec["text_sha256"])  # a no-op if already known
            else:
                self.state.enqueue(sec["unit_id"], rec["id"], sec["text_sha256"])
                if self._from_cache(rec, sec):
                    out.from_cache += 1
                    self.state.mark(sec["unit_id"], "done")
                else:
                    out.queued += 1
            sections.append(sec)
        out.removed = len(set(prev_secs) - {s["id"] for s in sections})
        out.ai_sections = len(sections)
        processed = {k: v for k, v in rec.items() if k not in ("provisions", "sections")}
        processed.update(sections=sections, tier=scr.final_tier, section_count=len(rec["sections"]),
                         pipeline={"processed_at": utc_now(), "new_version": out.new_version,
                                   "changed_sections": out.changed_sections})
        self.store.save(processed)
        return processed, out

    def _from_cache(self, rec: dict, sec: dict) -> bool:
        """Label a section from the model cache alone; False if any call it needs isn't cached."""
        if self.classifier is None:
            return False
        self.classifier.context = unit_context
        try:
            s1, labels = self.classifier.classify(unit_of(rec, sec))
            extraction = None
            if s1["qualifies"] and self.tasks is not None:
                extraction = self.tasks.extract(rec, sec, self.matcher)
        except CacheMiss:
            return False
        apply_result(sec, s1, labels, extraction)
        return True
