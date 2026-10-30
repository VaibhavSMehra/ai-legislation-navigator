"""Record and replay HTTP responses, for tests that use saved fixtures instead of live calls.

Both plug into HttpClient as its `session`. Responses are keyed by method and URL with the
api_key (and any other secret parameter) removed, so a fixture file never contains a key and a
replay matches whatever key the client adds. Bodies are stored as text (JSON and bill XML are
both UTF-8 text); binary bodies (PDF) are stored base64.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from navigator.sources.http import SECRET_PARAMS


def fixture_key(method: str, url: str, params: dict | None = None) -> str:
    """Method and full URL (with `params` merged in, as requests would send them), minus secrets."""
    if params:
        url = requests.Request(method, url, params=params).prepare().url
    parts = urlsplit(url)
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in SECRET_PARAMS)
    return f"{method.upper()} {urlunsplit(parts._replace(query=urlencode(query)))}"


def _response(url: str, status: int, content: bytes, content_type: str) -> requests.Response:
    r = requests.Response()
    r.status_code, r._content, r.url = status, content, url
    r.headers["Content-Type"] = content_type
    r.encoding = "utf-8"
    return r


class RecordingSession(requests.Session):
    """A real session that also keeps every response it got."""

    def __init__(self) -> None:
        super().__init__()
        self.recorded: dict[str, dict] = {}

    def request(self, method, url, **kwargs):  # noqa: D401 - same signature as requests.Session
        resp = super().request(method, url, **kwargs)
        ctype = resp.headers.get("Content-Type", "")
        binary = "pdf" in ctype or "octet-stream" in ctype
        self.recorded[fixture_key(method, url, kwargs.get("params"))] = {
            "status": resp.status_code, "content_type": ctype,
            "body": base64.b64encode(resp.content).decode() if binary else resp.content.decode("utf-8"),
            "base64": binary}
        return resp

    def save(self, path: Path, secrets: list[str] = ()) -> None:
        text = json.dumps(self.recorded, indent=1, ensure_ascii=False, sort_keys=True)
        for s in secrets:  # belt and braces: a key must never be in a fixture
            if s and s in text:
                raise RuntimeError("a secret value appears in the recorded responses; not saving")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")


class ReplaySession(requests.Session):
    """Serves saved responses; a request with no saved response fails the test loudly."""

    def __init__(self, recorded: dict[str, dict]) -> None:
        super().__init__()
        self.recorded = recorded
        self.calls: list[str] = []

    @classmethod
    def from_file(cls, path: Path) -> "ReplaySession":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def request(self, method, url, **kwargs):
        key = fixture_key(method, url, kwargs.get("params"))
        self.calls.append(key)
        if key not in self.recorded:
            raise AssertionError(f"no recorded response for {key}")
        r = self.recorded[key]
        body = base64.b64decode(r["body"]) if r.get("base64") else r["body"].encode("utf-8")
        return _response(url, r["status"], body, r["content_type"])
