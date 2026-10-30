"""Congress.gov API client (api.congress.gov/v3).

The API has no keyword or title search, so finding bills by title means
listing every bill in a Congress and filtering locally. List endpoints
paginate with `pagination.next` URLs, which do NOT include the API key,
so we add it on every request.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

from dotenv import load_dotenv

from navigator.sources.http import HttpClient, set_query_param

BASE_URL = "https://api.congress.gov/v3"
MAX_LIMIT = 250  # documented maximum page size for list endpoints

# Congress.gov bill types (lowercase in URLs).
BILL_TYPES = ["hr", "s", "hjres", "sjres", "hconres", "sconres", "hres", "sres"]


def load_api_key() -> str:
    """Read CONGRESS_API_KEY, falling back to GOVINFO_API_KEY. Never prints the key.

    Both APIs accept api.data.gov keys, so one key usually serves both.
    """
    load_dotenv()
    key = (os.getenv("CONGRESS_API_KEY") or os.getenv("GOVINFO_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("Set CONGRESS_API_KEY (or GOVINFO_API_KEY) in .env.")
    return key


class CongressClient:
    """Minimal Congress.gov client: bill listings (all, or updated in a window) and bill details."""

    def __init__(self, api_key: str, http: HttpClient | None = None, base_url: str = BASE_URL) -> None:
        self._api_key = api_key
        self.http = http or HttpClient()
        self.base_url = base_url.rstrip("/")

    def __repr__(self) -> str:
        return f"CongressClient(base_url={self.base_url!r})"  # keep the key out of reprs

    def _get(self, url: str) -> dict:
        url = set_query_param(url, "format", "json")
        return self.http.get(set_query_param(url, "api_key", self._api_key)).json()

    def _paginate(self, url: str | None, key: str) -> Iterator[dict]:
        while url:
            page = self._get(url)
            yield from page.get(key, [])
            url = (page.get("pagination") or {}).get("next")

    def list_bills(self, congress: int, bill_type: str) -> Iterator[dict]:
        """Yield every bill of `bill_type` in `congress`, following `pagination.next`."""
        yield from self._paginate(f"{self.base_url}/bill/{congress}/{bill_type}?limit={MAX_LIMIT}", "bills")

    def updated_bills(self, congress: int, from_dt: str, to_dt: str) -> Iterator[dict]:
        """Bills of `congress` updated between two UTC timestamps ("2026-10-29T00:00:00Z"), any type."""
        yield from self._paginate(f"{self.base_url}/bill/{congress}?fromDateTime={from_dt}&toDateTime={to_dt}"
                                  f"&sort=updateDate+asc&limit={MAX_LIMIT}", "bills")

    def bill(self, congress: int, bill_type: str, number: int) -> dict:
        """The bill detail record (title, sponsors, latest action, policy area, ...)."""
        return self._get(f"{self.base_url}/bill/{congress}/{bill_type}/{number}")["bill"]

    def bill_part(self, congress: int, bill_type: str, number: int, part: str, key: str) -> list[dict]:
        """A paginated sub-resource of a bill: part "text" (key "textVersions"), "committees", ..."""
        return list(self._paginate(f"{self.base_url}/bill/{congress}/{bill_type}/{number}/{part}?limit={MAX_LIMIT}", key))
