"""Federal bill identifiers: GovInfo package IDs, bill types and public page URLs.

Moved here from scripts/export_candidates.py and scripts/export_share_index.py so the pipeline
(src/navigator/pipeline) can use them; those scripts re-export the same names.
"""

from __future__ import annotations

import re

# GovInfo bill type code -> (citation prefix, Congress.gov URL segment).
BILL_TYPES = {
    "hr": ("H.R.", "house-bill"),
    "s": ("S.", "senate-bill"),
    "hres": ("H.Res.", "house-resolution"),
    "sres": ("S.Res.", "senate-resolution"),
    "hjres": ("H.J.Res.", "house-joint-resolution"),
    "sjres": ("S.J.Res.", "senate-joint-resolution"),
    "hconres": ("H.Con.Res.", "house-concurrent-resolution"),
    "sconres": ("S.Con.Res.", "senate-concurrent-resolution"),
}

# e.g. BILLS-119hr10210ih -> congress 119, type hr, number 10210, version ih
# Version codes are letters, occasionally followed by digits and letters (e.g. "eh1s").
PACKAGE_RE = re.compile(r"^BILLS-(\d+)([a-z]+?)(\d+)([a-z][a-z0-9]*)$")


def parse_package_id(pid: str) -> tuple[int, str, int, str]:
    m = PACKAGE_RE.match(pid)
    if not m or m.group(2) not in BILL_TYPES:
        raise ValueError(f"unrecognized package ID: {pid}")
    return int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)


def package_id(congress: int | str, bill_type: str, number: int | str, version: str) -> str:
    return f"BILLS-{congress}{bill_type.lower()}{number}{version.lower()}"


def links(package_id: str) -> tuple[str, str, str]:
    """(GovInfo HTML, GovInfo PDF, Congress.gov bill page) for a package."""
    congress, btype, number, _ = parse_package_id(package_id)
    slug = BILL_TYPES[btype][1]
    return (
        f"https://www.govinfo.gov/content/pkg/{package_id}/html/{package_id}.htm",
        f"https://www.govinfo.gov/content/pkg/{package_id}/pdf/{package_id}.pdf",
        f"https://www.congress.gov/bill/{congress}th-congress/{slug}/{number}",
    )
