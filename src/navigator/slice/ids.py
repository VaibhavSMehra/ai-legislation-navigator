"""Stable, namespaced node IDs that include the jurisdiction.

  bill     us-fed/119/hr/1234                 (later: us-ca/2025/sb/574)
  version  us-fed/119/hr/1234/v/ih
  section  us-fed/119/hr/1234/sec-5
           us-fed/119/s/1071/div-a/sec-1541   (divisions become a path segment)

The prefix comes from the jurisdiction's config entry (config/slice.yaml), never from code,
so state IDs can't collide with federal ones. Section slugs come from the section label;
when a bill reuses a label (two "Sec. 101"s) the later ones get "~<section index>".
"""

from __future__ import annotations

import re


def bill_id(prefix: str, session: str | int, bill_type: str, number: str | int) -> str:
    return f"{prefix}/{session}/{bill_type.lower()}/{number}"


def version_id(bill: str, version_code: str) -> str:
    return f"{bill}/v/{version_code.lower()}"


def section_slug(label: str, index: int) -> str:
    """'Sec. 5(b)' -> 'sec-5b'; 'Div. A, Sec. 101' -> 'div-a/sec-101'; unnumbered -> 'sec-i<index>'."""
    parts = []
    div = re.match(r"\s*Div\.\s*([A-Za-z0-9]+)\s*,\s*", label)
    if div:
        parts.append(f"div-{div.group(1).lower()}")
        label = label[div.end():]
    m = re.match(r"\s*Sec\.\s*(.*)$", label)
    if m:
        num = re.sub(r"[^0-9A-Za-z]+", "", m.group(1)).lower()
        parts.append(f"sec-{num}" if num else f"sec-i{index}")
    elif label.startswith("Preamble"):
        parts.append(f"preamble-{re.sub(r'[^0-9]', '', label) or index}")
    else:  # appropriations blocks, bodies without sections
        parts.append(f"part-i{index}")
    return "/".join(parts)


def section_ids(bill: str, labels: list[tuple[int, str]]) -> dict[int, str]:
    """section index -> ID for a bill's sections (index, label), keeping repeated labels unique."""
    out, seen = {}, set()
    for index, label in sorted(labels):
        sid = f"{bill}/{section_slug(label, index)}"
        if sid in seen:
            sid = f"{sid}~{index}"
        seen.add(sid)
        out[index] = sid
    return out
