"""The "Download report" file: one answer as a Word document (.docx) a reader can edit, comment on
and forward. Built from the same view the page shows (app/presentation.build), so the report and
the screen agree:

  heading    the question, when it was asked, what was searched (bills loaded, graph file)
  findings   what the loaded text doesn't contain, set apart, before the answer
  answer     the answer's sentences with their [n] source numbers
  table      a place comparison's side-by-side table; a landscape's counts (restrictive / enabling
             / both)
  bills      each bill: status and latest action, its one-line pitch, record, legal effect, official
             link; then its cited sections, numbered as in the answer, each quoted with a link to
             the official text and the time the bill was retrieved
  method     where the facts come from and what the report is not (legal advice)
"""

from __future__ import annotations

import io
import re
from datetime import datetime, timezone

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from navigator.slice.ontology import NAV, iri

ACCENT = RGBColor(0xB4, 0x6A, 0x12)
MUTED = RGBColor(0x5F, 0x63, 0x70)
METHOD = ("Every statement is drawn from the text of the loaded bills and cited to the section it rests on; "
          "numbers are computed from the data, not written by a model. A bill's status (law, pending, vetoed or "
          "failed) is read from its latest recorded action. One-line pitches and summaries marked AI-drafted "
          "were written by a local model from the bill's AI sections and checked against them. "
          "This is legal information drawn from bill text, not legal advice.")


def filename(question: str, when: datetime) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", question.lower()).strip("-")[:60] or "answer"
    return f"navigator-{slug}-{when:%Y%m%d-%H%M}.docx"


def _link(paragraph, url: str, text: str) -> None:
    """A clickable hyperlink run (python-docx has no direct API for one)."""
    rid = paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rid)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "1F5FAD")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    props.append(color)
    props.append(underline)
    run.append(props)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def _marks(marks: list[int]) -> str:
    return "".join(f" [{m}]" for m in marks)


def _muted(paragraph, text: str, size: float = 9):
    run = paragraph.add_run(text)
    run.font.size, run.font.color.rgb = Pt(size), MUTED
    return run


def build(state, r: dict, view: dict, when: datetime | None = None) -> bytes:
    """The .docx bytes for one answer (`r` from service.ask, `view` from presentation.build)."""
    when = when or datetime.now(timezone.utc)
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10.5)

    doc.add_heading("AI Legislation Navigator report", level=0)
    q = doc.add_paragraph()
    q.add_run(r["question"]).bold = True
    meta = doc.add_paragraph()
    _muted(meta, f"Generated {when:%B %d, %Y at %H:%M} UTC from {len(state.bills)} loaded bills "
                 f"({state.graph_file}). Source numbers in brackets point to the cited sections under each bill.")

    if view["findings"]:
        doc.add_heading("What the loaded bills don't contain", level=2)
        for f in view["findings"]:
            p = doc.add_paragraph(style="Intense Quote")
            p.add_run(f)

    if view["lede"]:
        doc.add_heading("Answer", level=1)
        doc.add_paragraph(" ".join(s["text"] + _marks(s["marks"]) for s in view["lede"]))
    elif r.get("notes"):
        doc.add_paragraph(" ".join(r["notes"]))
    for n in view["notes"]:
        _muted(doc.add_paragraph(), n)

    if view.get("compare"):
        _compare(doc, view["compare"])
    if r.get("landscape"):
        _landscape(doc, r["landscape"])

    if view["cards"]:
        doc.add_heading(f"Bills ({len(view['cards'])})", level=1)
        for c in view["cards"]:
            _card(doc, state, c)

    doc.add_heading("Sources and method", level=2)
    _muted(doc.add_paragraph(), METHOD, 9.5)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _compare(doc, t: dict) -> None:
    doc.add_heading(f"Side by side: {t['subject']}", level=1)
    table = doc.add_table(rows=1, cols=len(t["columns"]) + 1)
    table.style = "Light Grid Accent 1"
    for k, name in enumerate(["", *t["columns"]]):
        table.rows[0].cells[k].text = name
    for row in t["rows"]:
        cells = table.add_row().cells
        cells[0].text = row["label"]
        for k, c in enumerate(row["cells"], 1):
            if c.get("items"):  # every law, each with its source number
                cells[k].text = f"{len(c['items'])}: " + ", ".join(i["text"] + _marks(i["marks"]) for i in c["items"])
            else:
                cells[k].text = (c["text"] or "—") + _marks(c["marks"])


def _landscape(doc, ch: dict) -> None:
    e = ch.get("effect", {})
    doc.add_heading("Counts", level=1)
    p = doc.add_paragraph()
    p.add_run(f"{ch['bills']} bills, {ch['provisions']} sections. ")
    p.add_run(f"Legal effect: {e.get('restrictive', 0)} restrictive only, {e.get('enabling', 0)} enabling only, "
              f"{e.get('both', 0)} both.")
    if ch.get("by_stage"):
        _muted(doc.add_paragraph(), "How far they got: " + ", ".join(f"{s['label']} {s['count']}" for s in ch["by_stage"]
                                                                     if s["count"]), 9.5)


def _card(doc, state, c: dict) -> None:
    doc.add_heading(f"{c['bill']}: {c['title']}", level=2)
    status = doc.add_paragraph()
    run = status.add_run(c["stage"])
    run.bold, run.font.color.rgb = True, ACCENT
    latest = next((row["status"] for row in c["rows"] if row.get("status")), "")
    when = next((row["status_date"] for row in c["rows"] if row.get("status_date")), "")
    if latest:
        _muted(status, f"  ·  Latest action{f' ({when})' if when else ''}: {latest}", 9.5)
    pitch = c.get("pitch") or ({"text": c["tagline"], "marks": []} if c.get("tagline") else None)
    if pitch:
        p = doc.add_paragraph()
        p.add_run(pitch["text"] + _marks(pitch.get("marks", []))).italic = True
        _muted(p, "  (AI-drafted)")
    facts = [f"Sponsor: {c['sponsor']}" if c.get("sponsor") else "",
             f"Introduced: {c['introduced']}{' · ' + c['chamber'] if c.get('chamber') else ''}" if c.get("introduced") else "",
             f"Committee: {c['committee']}" if c.get("committee") else "",
             f"AI sections: {c['sections']}",
             "Legal effect: " + ", ".join(f"{v} {k}" for k, v in c["effect"].items()) if c.get("effect") else ""]
    _muted(doc.add_paragraph(), " · ".join(f for f in facts if f), 9.5)
    if c.get("official_url"):
        _link(doc.add_paragraph(), c["official_url"], "Official bill page")
    retrieved = state.graph.value(iri(c["id"]), NAV.retrievedAt)
    for row in c["rows"]:
        head = doc.add_paragraph()
        head.add_run(f"[{row['n']}] {row['section']}").bold = True
        if row.get("heading"):
            head.add_run(f" · {row['heading']}")
        ctx = row.get("context")
        quote = doc.add_paragraph(style="Quote")
        if ctx:
            quote.add_run(f"“{ctx['before']}")
            hit = quote.add_run(ctx["match"])
            hit.font.highlight_color = WD_COLOR_INDEX.YELLOW
            quote.add_run(f"{ctx['after']}”")
        else:
            quote.add_run(f"“{row['quote']}”")
        src = doc.add_paragraph()
        if row.get("deep_link"):
            _link(src, row["deep_link"], "Open official text")
        if retrieved is not None:
            _muted(src, f"   Retrieved {str(retrieved)[:10]}", 8.5)
