"""Extract plain text and titles from bill XML."""

from __future__ import annotations

import re

from lxml import etree

DC_TITLE = "{http://purl.org/dc/elements/1.1/}title"

# Resolve no external entities or DTDs; bill XML references a DTD we don't need.
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, recover=True)


def parse(xml: bytes) -> etree._Element:
    return etree.fromstring(xml, _PARSER)


def full_text(root: etree._Element) -> str:
    """All text in the document, with whitespace normalized.

    Text fragments are joined with spaces: bill XML puts headers and body text in
    adjacent elements (<header>Agency</header><text>The term...), and joining
    them directly would produce "AgencyThe term" and break word-boundary matching.
    """
    return " ".join(" ".join(root.itertext()).split())


# Dublin Core titles start with a citation, e.g. "119 HR 4873 IH: ", "119 S3774 IS: ", or "S1071 ENR: ".
_CITATION_PREFIX = re.compile(r"^(?:\d+\s+)?[A-Z.]+\s*\d+\s+[A-Z]+:\s*")


def title(root: etree._Element) -> str | None:
    """Best available title: Dublin Core title (citation prefix removed), then the official title."""
    for xpath in (f".//{DC_TITLE}", ".//official-title"):
        el = root.find(xpath)
        if el is not None:
            text = _CITATION_PREFIX.sub("", " ".join(" ".join(el.itertext()).split()))
            if text:
                return text
    return None
