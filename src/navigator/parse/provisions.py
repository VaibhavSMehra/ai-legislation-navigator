"""Split bill XML into provisions.

A provision is a subsection, or a whole section when it has no subsections. Other units:
- Text inserted into existing law (`quoted-block`) stays with the provision that inserts
  it: "Section 553(b) of title 5 is amended by adding ..." is one amending provision,
  and the sections inside the inserted text are not split out.
- Appropriations bills use `appropriations-*` headings instead of sections; each
  lowest-level appropriations block outside a section is one provision.
- Each `whereas` clause of a preamble is one provision.
- A body with no sections or appropriations blocks (common in simple resolutions)
  is one provision.

Definitions sections are flagged so callers can treat them separately.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import etree

from navigator.parse.text import full_text

APPROPRIATIONS = ("appropriations-major", "appropriations-intermediate", "appropriations-small")
DEFINITIONS_HEADING = re.compile(r"\bdefinitions?\b", re.IGNORECASE)


@dataclass(frozen=True)
class Provision:
    label: str  # e.g. "Sec. 3(b)", "Div. A, Sec. 101", "Preamble ¶2"
    heading: str  # section heading (or appropriations heading path)
    subheading: str  # subsection heading, if any
    text: str  # full provision text, including any quoted blocks
    kind: str  # section | subsection | appropriations | whereas | body
    definitions: bool
    section: str = ""  # enclosing section label, e.g. "Sec. 3" (windows never cross sections)
    body: str = ""  # text without this provision's own enum and heading

    @property
    def section_label(self) -> str:
        return self.section or self.label

    @property
    def body_text(self) -> str:
        return self.body or self.text

    @property
    def context(self) -> str:
        """Headings, for matching terms that appear only in a heading."""
        return " ".join(x for x in (self.heading, self.subheading) if x)


def _in_quoted_block(el: etree._Element) -> bool:
    return any(a.tag == "quoted-block" for a in el.iterancestors())


def _clean(s: str | None) -> str:
    return " ".join((s or "").split())


def _enum(el: etree._Element) -> str:
    return _clean(el.findtext("enum")).rstrip(".")


def _division_prefix(el: etree._Element) -> str:
    for a in el.iterancestors("division"):
        return f"Div. {_enum(a)}, "
    return ""


def _own_text(el: etree._Element, skip: tuple[str, ...] = ("enum", "header")) -> str:
    """Text of `el` without its direct children in `skip` (by default its own number and heading)."""
    parts = [el.text or ""]
    for child in el:
        if child.tag not in skip:
            parts.append(" ".join(child.itertext()))
        parts.append(child.tail or "")
    return _clean(" ".join(parts))


def _lead_text(section: etree._Element) -> str:
    """Section text outside its enum, header, and subsections (e.g. an introductory sentence)."""
    return _own_text(section, ("enum", "header", "subsection"))


def _section_provisions(section: etree._Element) -> list[Provision]:
    num = f"{_division_prefix(section)}Sec. {_enum(section)}"
    heading = _clean(section.findtext("header"))
    is_defs = bool(DEFINITIONS_HEADING.search(heading))
    subsections = section.findall("subsection")
    if not subsections:
        return [Provision(num, heading, "", full_text(section), "section", is_defs, num, _own_text(section))]

    out = []
    lead = _lead_text(section)
    if lead:
        out.append(Provision(num, heading, "", lead, "section", is_defs, num, lead))
    for sub in subsections:
        subheading = _clean(sub.findtext("header"))
        out.append(Provision(
            f"{num}{_enum(sub)}", heading, subheading, full_text(sub), "subsection",
            is_defs or bool(DEFINITIONS_HEADING.search(subheading)), num, _own_text(sub),
        ))
    return out


def _appropriations_provisions(body: etree._Element) -> list[Provision]:
    out = []
    for el in body.iter(*APPROPRIATIONS):
        if _in_quoted_block(el) or any(True for _ in el.iterancestors("section")):
            continue
        # Only leaf blocks; their ancestors' headings become the heading path.
        if any(True for _ in el.iterdescendants(*APPROPRIATIONS, "section")):
            continue
        path = [_clean(a.findtext("header")) for a in reversed(list(el.iterancestors(*APPROPRIATIONS)))]
        path.append(_clean(el.findtext("header")))
        heading = " / ".join(p for p in path if p)
        label = f"Approp.: {heading[:80]}"
        out.append(Provision(label, heading, "", full_text(el), "appropriations", False, label, _own_text(el)))
    return out


def provisions(root: etree._Element) -> list[Provision]:
    """Return the provisions of a bill or resolution: preamble, then sections, then appropriations blocks."""
    out = []
    for i, w in enumerate((w for w in root.iter("whereas") if not _in_quoted_block(w)), 1):
        out.append(Provision(f"Preamble ¶{i}", "Preamble", "", full_text(w), "whereas", False))

    bodies = [b for b in root.iter("legis-body", "resolution-body") if not _in_quoted_block(b)] or [root]
    for body in bodies:
        found = []
        for section in body.iter("section"):
            if not _in_quoted_block(section):
                found.extend(_section_provisions(section))
        found.extend(_appropriations_provisions(body))
        if not found:
            found = [Provision("Text", "", "", full_text(body), "body", False)]
        out.extend(found)
    return out
