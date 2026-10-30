"""Shared HTTP client: timeouts, retries with exponential backoff, polite delays.

Every API client in this project should send requests through `HttpClient` so
rate limiting and retry behavior live in one place.
"""

from __future__ import annotations

import logging
import random
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

log = logging.getLogger(__name__)

# Status codes worth retrying: rate limiting and transient server errors.
RETRY_STATUSES = {429, 500, 502, 503, 504}

# Query parameters that carry secrets and must never appear in logs or errors.
SECRET_PARAMS = {"api_key", "key"}  # GovInfo and Congress.gov use api_key; LegiScan uses key


def redact_url(url: str) -> str:
    """Return `url` with secret query parameters replaced by '***'."""
    parts = urlsplit(url)
    query = [(k, "***" if k in SECRET_PARAMS else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def set_query_param(url: str, name: str, value: str) -> str:
    """Return `url` with query parameter `name` set to `value`, replacing any existing value.

    Used to add API keys to pagination URLs (GovInfo `nextPage`, Congress.gov
    `pagination.next`), which the APIs return without the key.
    """
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != name]
    query.append((name, value))
    return urlunsplit(parts._replace(query=urlencode(query)))


class HttpError(RuntimeError):
    """Raised when a request fails after all retries. The message never contains secrets."""


class HttpClient:
    """A thin wrapper around `requests.Session` with polite, resilient defaults.

    Args:
        timeout: (connect, read) timeout in seconds.
        max_retries: retry attempts after the first try.
        backoff_base: first backoff delay in seconds; doubles on each retry.
        delay: minimum seconds between consecutive requests (politeness).
        session: an existing session, mainly so tests can inject a fake.
    """

    def __init__(
        self,
        timeout: tuple[float, float] = (10, 60),
        max_retries: int = 5,
        backoff_base: float = 2.0,
        delay: float = 1.0,
        session: requests.Session | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.delay = delay
        self.session = session or requests.Session()
        self._last_request = 0.0

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Send a request, retrying transient failures. Returns a 2xx response."""
        kwargs.setdefault("timeout", self.timeout)
        safe_url = redact_url(url)

        for attempt in range(self.max_retries + 1):
            self._wait_politely()
            try:
                resp = self.session.request(method, url, **kwargs)
            # ChunkedEncodingError: the connection dropped mid-body (seen on large bulk zips).
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
                # Don't chain the exception: its message can include the full URL with the key.
                if attempt == self.max_retries:
                    raise HttpError(f"{method} {safe_url} failed: {type(exc).__name__}") from None
                wait = self._backoff(attempt)
                log.warning("%s %s: %s; retrying in %.1fs", method, safe_url, type(exc).__name__, wait)
                time.sleep(wait)
                continue

            if resp.status_code in RETRY_STATUSES and attempt < self.max_retries:
                wait = self._retry_after(resp) or self._backoff(attempt)
                log.warning("%s %s: HTTP %s; retrying in %.1fs", method, safe_url, resp.status_code, wait)
                time.sleep(wait)
                continue

            if not resp.ok:
                raise HttpError(f"{method} {safe_url} failed: HTTP {resp.status_code}")
            return resp

        raise AssertionError("unreachable")  # the loop always returns or raises

    def get(self, url: str, **kwargs) -> requests.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self.request("POST", url, **kwargs)

    def _wait_politely(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_request = time.monotonic()

    def _backoff(self, attempt: int) -> float:
        # Exponential backoff with jitter so parallel jobs don't retry in lockstep.
        return self.backoff_base * (2**attempt) + random.uniform(0, 1)

    @staticmethod
    def _retry_after(resp: requests.Response) -> float | None:
        """Seconds from a numeric Retry-After header, if the server sent one."""
        value = resp.headers.get("Retry-After")
        try:
            return float(value) if value is not None else None
        except ValueError:
            return None  # HTTP-date form; fall back to our own backoff
