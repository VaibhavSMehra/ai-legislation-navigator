"""Official bill links, per jurisdiction: the legislature's own bill page, never a news site.

Used only when the bill record doesn't already carry an official URL. Each resolver builds the
URL from identifiers the record has (session, bill type, number) and returns None when it
can't, so the app shows "No official link" instead of a guess. Federal and California so far.

`deep_link` adds a text fragment (#:~:text=...) with the first words of a quoted span, so
browsers that support it scroll to and highlight the passage; others ignore the fragment.
"""

from __future__ import annotations

import re
from urllib.parse import quote

# congress.gov path segment per bill type
FEDERAL_TYPES = {
    "hr": "house-bill", "s": "senate-bill",
    "hjres": "house-joint-resolution", "sjres": "senate-joint-resolution",
    "hconres": "house-concurrent-resolution", "sconres": "senate-concurrent-resolution",
    "hres": "house-resolution", "sres": "senate-resolution",
}
CA_TYPES = {"sb": "SB", "ab": "AB", "sjr": "SJR", "ajr": "AJR", "scr": "SCR", "acr": "ACR",
            "sr": "SR", "hr": "HR", "sca": "SCA", "aca": "ACA"}
FRAGMENT_WORDS = 8


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _federal(session: str, bill_type: str, number: int | str) -> dict | None:
    seg = FEDERAL_TYPES.get(bill_type.lower())
    if not seg or not str(session).isdigit() or not str(number).isdigit():
        return None
    page = f"https://www.congress.gov/bill/{ordinal(int(session))}-congress/{seg}/{int(number)}"
    return {"page": page, "text": page + "/text"}


def _california(session: str, bill_type: str, number: int | str) -> dict | None:
    # leginfo bill_id = start year + end year + "0" (regular session) + type + number, e.g. 202520260SB574
    m = re.fullmatch(r"(\d{4})-(\d{4})", str(session))
    typ = CA_TYPES.get(bill_type.lower())
    if not m or not typ or not str(number).isdigit():
        return None
    bill_id = f"{m.group(1)}{m.group(2)}0{typ}{int(number)}"
    base = "https://leginfo.legislature.ca.gov/faces"
    return {"page": f"{base}/billNavClient.xhtml?bill_id={bill_id}", "text": f"{base}/billTextClient.xhtml?bill_id={bill_id}"}


RESOLVERS = {"US-federal": _federal, "US-CA": _california}


def official_urls(jurisdiction: str, session: str, bill_type: str, number: int | str) -> dict | None:
    """{"page": bill page, "text": bill text page} or None if this jurisdiction or bill can't be resolved."""
    resolver = RESOLVERS.get(jurisdiction)
    return resolver(session, bill_type, number) if resolver else None


def deep_link(url: str | None, quote_text: str, words: int = FRAGMENT_WORDS) -> str | None:
    """`url` with a text fragment for the first `words` words of the quote (None stays None)."""
    if not url:
        return None
    head = " ".join(quote_text.split()[:words])
    # "-", "," and "&" are syntax inside a text fragment, so all three must be percent-encoded.
    return f"{url.split('#', 1)[0]}#:~:text={quote(head, safe='').replace('-', '%2D')}" if head else url
