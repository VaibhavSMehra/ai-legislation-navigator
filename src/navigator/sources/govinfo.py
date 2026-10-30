"""GovInfo API client (api.govinfo.gov).

GovInfo paginates in two different ways, and this client supports both:

- The search service (`POST /search`) takes an `offsetMark` cursor in the JSON
  body ("*" for the first page) and returns the next cursor as `offsetMark`.
  It never returns `nextPage`. The cursor stays non-null even after the last
  page, so we stop when a page comes back empty or we've seen `count` results.
- The GET services (`/collections`, `/published`, ...) return a `nextPage`
  URL. Those URLs do NOT include the API key, so we add it on every request.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from urllib.parse import urlencode, urlsplit

from dotenv import load_dotenv

from navigator.sources.http import HttpClient, set_query_param

BASE_URL = "https://api.govinfo.gov"
MAX_PAGE_SIZE = 1000  # documented maximum for the search service
DEFAULT_SORTS = [{"field": "score", "sortOrder": "DESC"}]


def load_api_key() -> str:
    """Read GOVINFO_API_KEY from the environment or `.env`. Never prints the key."""
    load_dotenv()
    key = os.getenv("GOVINFO_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GOVINFO_API_KEY is not set. Add it to .env (see .env.example).")
    return key


class GovInfoClient:
    """Minimal GovInfo client covering search and nextPage-style GET pagination."""

    def __init__(self, api_key: str, http: HttpClient | None = None, base_url: str = BASE_URL) -> None:
        self._api_key = api_key
        self.http = http or HttpClient()
        self.base_url = base_url.rstrip("/")
        self.last_count: int | None = None  # total matches reported by the latest search

    def __repr__(self) -> str:
        return f"GovInfoClient(base_url={self.base_url!r})"  # keep the key out of reprs

    def _with_key(self, url: str) -> str:
        """Return `url` with `api_key` set, replacing any existing value."""
        return set_query_param(url, "api_key", self._api_key)

    def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        page_size: int = MAX_PAGE_SIZE,
        sorts: list[dict] | None = None,
        result_level: str = "package",
    ) -> Iterator[dict]:
        """Yield search results for `query`, following `offsetMark` across pages.

        After iteration, `self.last_count` holds the total match count the API reported.

        Args:
            query: GovInfo query string, e.g. 'collection:BILLS congress:119 "machine learning"'.
            limit: stop after this many results (None = all).
            page_size: results per request, capped at the API's maximum.
            sorts: sort spec; defaults to relevance.
            result_level: "package" gives one record per package (bill version).
        """
        if limit is not None:
            page_size = min(page_size, limit)  # don't download more than a test run needs
        page_size = max(1, min(page_size, MAX_PAGE_SIZE))

        url = self._with_key(f"{self.base_url}/search")
        offset_mark = "*"
        seen = 0
        self.last_count = None

        while True:
            body = {
                "query": query,
                "pageSize": page_size,
                "offsetMark": offset_mark,
                "sorts": sorts or DEFAULT_SORTS,
                "resultLevel": result_level,
            }
            data = self.http.post(url, json=body).json()
            results = data.get("results") or []
            self.last_count = data.get("count", self.last_count)

            for item in results:
                yield item
                seen += 1
                if limit is not None and seen >= limit:
                    return

            next_mark = data.get("offsetMark")
            # Stop conditions, since the API keeps returning a cursor on the last page.
            if not results or not next_mark or next_mark == offset_mark:
                return
            if self.last_count is not None and seen >= self.last_count:
                return
            offset_mark = next_mark

    def modified_since(self, collection: str, since: str, **params) -> Iterator[dict]:
        """Packages in `collection` modified since a UTC timestamp ("2026-10-29T00:00:00Z"), each
        {packageId, lastModified, docClass, congress, dateIssued, title, packageLink}. Extra
        params narrow the listing (congress=119, docClass="hr")."""
        for page in self.paginate_get(f"/collections/{collection}/{since}",
                                      {"pageSize": MAX_PAGE_SIZE, "offsetMark": "*", **params}):
            yield from page.get("packages", [])

    def package_content(self, package_id: str, content_type: str = "xml") -> bytes:
        """A package's content (xml, htm, pdf, mods, ...), kept in memory."""
        return self.http.get(self._with_key(f"{self.base_url}/packages/{package_id}/{content_type}")).content

    def paginate_get(self, path_or_url: str, params: dict | None = None) -> Iterator[dict]:
        """Yield each JSON page from a GET endpoint, following `nextPage` until it is null.

        `path_or_url` may be an API path ("/published/2026-01-01") or a full URL.
        The API key is added to every request, including the nextPage URLs.
        """
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}{path_or_url}"
        if params:
            sep = "&" if urlsplit(url).query else "?"
            url = f"{url}{sep}{urlencode(params)}"

        while url:
            page = self.http.get(self._with_key(url)).json()
            yield page
            url = page.get("nextPage")
