"""Pagination tests for the GovInfo client, using a fake HTTP session (no network)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from navigator.sources import http as http_mod
from navigator.sources.govinfo import GovInfoClient
from navigator.sources.http import HttpClient

KEY = "TESTKEY"


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200, headers: dict | None = None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self) -> dict:
        return self._payload


class FakeSession:
    """Returns queued responses in order and records every call."""

    def __init__(self, responses: list[FakeResponse]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, "json": kwargs.get("json")})
        return self.responses.pop(0)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(http_mod.time, "sleep", lambda s: None)


def make_client(responses):
    session = FakeSession(responses)
    client = GovInfoClient(KEY, http=HttpClient(session=session, delay=0))
    return client, session


def test_get_pagination_follows_next_page_and_appends_key():
    # nextPage URLs from GovInfo omit the API key, as these mocked ones do.
    pages = [
        FakeResponse({"packages": [1], "nextPage": "https://api.govinfo.gov/published/2026-01-01?offsetMark=AAA&pageSize=1"}),
        FakeResponse({"packages": [2], "nextPage": "https://api.govinfo.gov/published/2026-01-01?offsetMark=BBB&pageSize=1"}),
        FakeResponse({"packages": [3], "nextPage": None}),
    ]
    client, session = make_client(pages)

    got = list(client.paginate_get("/published/2026-01-01", params={"offsetMark": "*", "pageSize": 1}))

    assert [p["packages"] for p in got] == [[1], [2], [3]]
    assert len(session.calls) == 3
    for call in session.calls:
        qs = parse_qs(urlsplit(call["url"]).query)
        assert qs["api_key"] == [KEY]  # present exactly once on every request
    assert parse_qs(urlsplit(session.calls[1]["url"]).query)["offsetMark"] == ["AAA"]
    assert parse_qs(urlsplit(session.calls[2]["url"]).query)["offsetMark"] == ["BBB"]


def test_search_follows_offset_mark_and_stops_on_empty_page():
    # The real API keeps returning an offsetMark after the last page, so an
    # empty page has to end the loop.
    # count is set higher than the real total so only the empty page can end the loop.
    pages = [
        FakeResponse({"count": 99, "offsetMark": "m1", "results": [{"packageId": "A"}, {"packageId": "B"}]}),
        FakeResponse({"count": 99, "offsetMark": "m2", "results": [{"packageId": "C"}]}),
        FakeResponse({"count": 99, "offsetMark": "m3", "results": []}),
    ]
    client, session = make_client(pages)

    ids = [r["packageId"] for r in client.search("q", page_size=2)]

    assert ids == ["A", "B", "C"]
    assert [c["json"]["offsetMark"] for c in session.calls] == ["*", "m1", "m2"]
    assert all(c["method"] == "POST" for c in session.calls)
    assert all(parse_qs(urlsplit(c["url"]).query)["api_key"] == [KEY] for c in session.calls)


def test_search_stops_at_count_without_extra_request():
    pages = [
        FakeResponse({"count": 3, "offsetMark": "m1", "results": [{"packageId": "A"}, {"packageId": "B"}]}),
        FakeResponse({"count": 3, "offsetMark": "m2", "results": [{"packageId": "C"}]}),
    ]
    client, session = make_client(pages)

    assert [r["packageId"] for r in client.search("q", page_size=2)] == ["A", "B", "C"]
    assert len(session.calls) == 2
    assert client.last_count == 3


def test_search_respects_limit_and_shrinks_page_size():
    pages = [FakeResponse({"count": 500, "offsetMark": "m1", "results": [{"packageId": "A"}, {"packageId": "B"}]})]
    client, session = make_client(pages)

    assert [r["packageId"] for r in client.search("q", limit=2)] == ["A", "B"]
    assert len(session.calls) == 1
    assert session.calls[0]["json"]["pageSize"] == 2


def test_retries_429_then_succeeds():
    pages = [
        FakeResponse({}, status=429, headers={"Retry-After": "1"}),
        FakeResponse({"count": 1, "offsetMark": "m1", "results": [{"packageId": "A"}]}),
    ]
    client, session = make_client(pages)

    assert [r["packageId"] for r in client.search("q")] == ["A"]
    assert len(session.calls) == 2


def test_errors_never_contain_the_key():
    client, _ = make_client([FakeResponse({}, status=403)])
    with pytest.raises(http_mod.HttpError) as exc:
        list(client.search("q"))
    assert KEY not in str(exc.value)
    assert KEY not in repr(client)
