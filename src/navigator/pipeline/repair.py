"""Repair mojibake in stored records: UTF-8 text that was decoded as Latin-1 or Windows-1252.

Before the decoder was fixed, LegiScan HTML with no declared charset (California's pages) was read
as Latin-1, so "’" was stored as the three characters "â\\x80\\x99", "—" as "â\\x80\\x94", "§" as "Â§".
A few pages were already double-encoded upstream ("â€œ" for “, Windows-1252 style). The bill text
isn't kept, so the records are repaired in place, not re-fetched:

  fix_text(s)      reverse the wrong decode, one sequence at a time: a run of characters whose
                   Windows-1252 (else Latin-1) bytes form one valid UTF-8 character is replaced by
                   that character. Returns the text and an offset map (old offset -> new offset).
                   A lone "Â" before whitespace (or at the end) is dropped: it was a non-breaking
                   space ("Â" + NBSP) whose NBSP the parser had already turned into a space.
  repair_record    every section's text, quotes and extraction text; every offset into a section
                   (start/end, quote_start/quote_end, ai_spans) moved with the map; text_sha256 and
                   chars recomputed. Labels and classifications are kept: the words are the same.

python -m navigator.pipeline.repair [--dry-run]   repairs data/pipeline/records, rewrites the repaired
bills in the graph store, then export and rebuild the semantic index as after any pipeline run.
"""

from __future__ import annotations

import argparse
import bisect
import re

from navigator.pipeline.sources.base import sha256

# Text that may hold mojibake: any character whose Windows-1252/Latin-1 byte is >= 0x80.
SUSPECT = re.compile("[\u0080-ÿŒœŠšŸŽžƒˆ˜–—"
                     "‘-„†-•…‰‹›€™]")


def _byte(ch: str) -> int | None:
    """The single byte `ch` came from when UTF-8 was misread as Windows-1252 (or Latin-1)."""
    for enc in ("cp1252", "latin-1"):
        try:
            b = ch.encode(enc)
        except UnicodeEncodeError:
            continue
        return b[0] if len(b) == 1 else None
    return None


def fix_text(s: str) -> tuple[str, list[tuple[int, int]]]:
    """(fixed text, shifts): shifts is a sorted list of (old offset where a run ended, characters
    removed so far), for `new_offset`. Text with nothing to fix comes back unchanged."""
    if not SUSPECT.search(s):
        return s, []
    out, shifts, removed, i, n = [], [], 0, 0, len(s)
    while i < n:
        if s[i] == "Â" and (i + 1 == n or s[i + 1].isspace() and s[i + 1] != " "):
            removed += 1
            shifts.append((i + 1, removed))
            i += 1
            continue
        lead = _byte(s[i])
        need = 1 if lead and 0xC2 <= lead <= 0xDF else 2 if lead and 0xE0 <= lead <= 0xEF else \
            3 if lead and 0xF0 <= lead <= 0xF4 else 0
        if need and i + need < n:
            bs = [lead] + [_byte(c) for c in s[i + 1:i + 1 + need]]
            if len(bs) == need + 1 and all(b is not None and 0x80 <= b <= 0xBF for b in bs[1:]):
                try:
                    ch = bytes(bs).decode("utf-8")
                except UnicodeDecodeError:
                    ch = None
                if ch is not None:
                    out.append(ch)
                    removed += need + 1 - len(ch)
                    shifts.append((i + need + 1, removed))
                    i += need + 1
                    continue
        out.append(s[i])
        i += 1
    return "".join(out), shifts


def new_offset(off: int, shifts: list[tuple[int, int]]) -> int:
    """An offset into the old text, as an offset into the fixed text."""
    k = bisect.bisect_right([e for e, _ in shifts], off)
    return off - (shifts[k - 1][1] if k else 0)


OFFSET_KEYS = (("start", "end"), ("quote_start", "quote_end"))


def _move(obj, shifts) -> None:
    """Move every start/end-style offset in a section's nested fields (in place)."""
    if isinstance(obj, dict):
        for a, b in OFFSET_KEYS:
            if isinstance(obj.get(a), int) and isinstance(obj.get(b), int):
                obj[a], obj[b] = new_offset(obj[a], shifts), new_offset(obj[b], shifts)
        for v in obj.values():
            _move(v, shifts)
    elif isinstance(obj, list):
        for v in obj:
            _move(v, shifts)


def _fix_strings(obj):
    """Fix every string in a nested structure (quotes, names); offsets are handled separately."""
    if isinstance(obj, str):
        return fix_text(obj)[0]
    if isinstance(obj, list):
        return [_fix_strings(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _fix_strings(v) for k, v in obj.items()}
    return obj


def repair_record(rec: dict) -> int:
    """Repair a record in place. Returns how many sections changed."""
    changed = 0
    for sec in rec.get("sections", []):
        before = repr(sec)
        fixed, shifts = fix_text(sec.get("text", ""))
        if fixed != sec.get("text", ""):
            for key in ("sentences", "ai_terms", "labels", "extraction"):
                if key in sec:
                    _move(sec[key], shifts)
            sec["ai_spans"] = [[new_offset(s, shifts), new_offset(e, shifts), *rest] for s, e, *rest in sec.get("ai_spans", [])]
            if isinstance(sec.get("extraction"), dict) and sec["extraction"].get("text") is not None:
                sec["extraction"]["text"] = fixed
            sec["text"], sec["text_sha256"], sec["chars"] = fixed, sha256(fixed), len(fixed)
        for key in list(sec):  # every other string: quotes, defined terms, span labels, names
            if key not in ("text", "text_sha256", "id", "unit_id", "source_ref"):
                sec[key] = _fix_strings(sec[key])
        changed += repr(sec) != before
    for key in ("title", "description", "summary"):
        if rec.get(key):
            new = _fix_strings(rec[key])
            if new != rec[key]:
                rec[key] = new
                changed += changed == 0  # a record with only a garbled title still counts as repaired
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m navigator.pipeline.repair", description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="report what would change; write nothing")
    args = ap.parse_args(argv)
    from navigator.pipeline.run import RunLock
    from navigator.pipeline.store import RecordStore
    with RunLock():
        store = RecordStore()
        repaired = []
        for rec in store.all():
            if repair_record(rec):
                repaired.append(rec)
        print(f"{len(repaired)} records with mojibake ({sum(1 for r in repaired if r['jurisdiction'] == 'US-CA')} California)")
        if args.dry_run:
            return 0
        from navigator.pipeline.graph import GraphStore
        graph = GraphStore()
        in_graph = set(graph.bill_ids())
        failed = []
        for rec in repaired:
            store.save(rec)
            if rec["id"] in in_graph:
                r = graph.upsert_bill(rec)
                if not r.ok:
                    failed.append((rec["id"], r.reason))
        print(f"saved {len(repaired)} records; rewrote {sum(1 for r in repaired if r['id'] in in_graph) - len(failed)} "
              f"bills in the graph; {len(failed)} rejected: {failed[:5]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
