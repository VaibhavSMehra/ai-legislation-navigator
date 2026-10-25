"""Search vocabulary: parse the team's "AI Search Vocabulary" document into data/vocabulary.md.

The document (V3.3.1) has numbered sections:
  1-7   AI terms with Relation (Same as / Narrower / Broader / Related) and Signal
        (Strong / Moderate / Context / Watch)
  8     governance and obligation terms (Related; none counts alone -> signal Context)
  9     false positives with a rule per word or pattern
  10    arbitration impact terms (group, impact High/Medium, AAA code area)

Each term cell may hold several variants ("AI / A.I.", "AI-enabled, AI-powered"); they are
split for matching but kept together as one concept. The markdown is regenerated from the
document, so edits belong in the document.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SECTION = re.compile(r"^(\d+)\.\s+(.+)$")


def _text(el) -> str:
    return " ".join("".join(el.itertext()).split())


def parse_docx(path: Path) -> dict:
    """Sections with their intro text and table rows, in document order."""
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    sections, current = [], None
    for el in root.find(W + "body"):
        if el.tag == W + "p":
            style = el.find(f"{W}pPr/{W}pStyle")
            style = style.get(W + "val") if style is not None else ""
            text = _text(el)
            if style == "Heading2" and (m := _SECTION.match(text)):
                current = {"number": int(m.group(1)), "title": m.group(2), "intro": [], "header": [], "rows": []}
                sections.append(current)
            elif style == "Heading2":
                current = None
            elif current is not None and text:
                current["intro"].append(text)
        elif el.tag == W + "tbl" and current is not None:
            rows = [[_text(tc) for tc in tr.iter(W + "tc")] for tr in el.iter(W + "tr")]
            current["header"], current["rows"] = rows[0], rows[1:]
    return {"sections": sections, "source": path.name,
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def variants(term: str) -> list[str]:
    """Split a term cell into matchable variants; drop parentheticals like "(computing sense)".

    "gait, voice or iris recognition" shares its last word: gait recognition, voice recognition,
    iris recognition (otherwise "voice" alone would become a term).
    """
    base = re.sub(r"\([^)]*\)", "", term)
    out = []
    for group in re.split(r"\s+/\s+", base):
        parts = [p.strip(" .") for p in re.split(r",\s+|\s+or\s+", group) if p.strip(" .")]
        if len(parts) > 1 and len(parts[-1].split()) > 1 and all(len(p.split()) == 1 for p in parts[:-1]):
            tail = parts[-1].split()[-1]
            parts = [f"{p} {tail}" for p in parts[:-1]] + [parts[-1]]
        out += parts
    return out


def concepts(doc: dict) -> list[dict]:
    """AI-identifying and governance terms (sections 1-8) as concept records."""
    out = []
    for s in doc["sections"]:
        if not 1 <= s["number"] <= 8:
            continue
        for r in s["rows"]:
            if s["number"] == 8:  # Term || What it signals
                rec = {"term": r[0], "relation": "Related", "signal": "Context", "notes": r[1]}
            else:
                rec = {"term": r[0], "relation": r[1], "signal": r[2], "notes": r[3] if len(r) > 3 else ""}
            out.append({**rec, "section": s["number"], "section_title": s["title"], "variants": variants(r[0])})
    return out


def render_markdown(doc: dict, coverage) -> str:
    """Markdown with one table per section. `coverage(variant)` -> scan terms that match it."""
    lines = [
        "# AI search vocabulary",
        "",
        f"Generated from `{doc['source']}` (sha256 {doc['source_sha256'][:12]}) by "
        "`scripts/slice_prep.py vocabulary`. Edit the document, not this file.",
        "",
        "Signal: **Strong** flags a provision alone; **Moderate** needs a second term or the bill's "
        "definitions; **Context** counts only beside a Strong or Moderate term in the same section; "
        "**Watch** is a common false positive and never counts alone.",
        "",
        "`In scan` lists the `config/terms.yaml` terms that already match a variant; blank means our "
        "current candidate scan would not find it.",
        "",
    ]
    for s in doc["sections"]:
        lines += [f"## {s['number']}. {s['title']}", ""]
        if s["number"] <= 8:
            lines += ["| Term | Variants | Relation | Signal | In scan | Notes |", "|---|---|---|---|---|---|"]
            for c in (c for c in concepts(doc) if c["section"] == s["number"]):
                cov = sorted({t for v in c["variants"] for t in coverage(v)})
                lines.append(f"| {c['term']} | {'; '.join(c['variants'])} | {c['relation']} | {c['signal']} | "
                             f"{', '.join(cov)} | {c['notes']} |")
        else:
            lines += ["| " + " | ".join(s["header"]) + " |", "|" + "---|" * len(s["header"])]
            lines += ["| " + " | ".join(r) + " |" for r in s["rows"]]
        lines.append("")
    return "\n".join(lines)
