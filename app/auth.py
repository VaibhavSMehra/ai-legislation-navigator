"""Optional password gate. If APP_PASSWORD is set, every page and API route except
/api/health, /health and /login needs a signed, HTTP-only session cookie.

The cookie value is "<expiry>.<HMAC-SHA256(expiry)>" keyed with SESSION_SECRET. Without
SESSION_SECRET a random key is made per process, so sessions end when the app restarts.
Secrets come from the environment only; nothing here logs or returns them.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import os
import secrets
import time

COOKIE = "ailn_session"
MAX_AGE = 12 * 3600
OPEN_PATHS = {"/api/health", "/health", "/login"}
_FALLBACK_KEY = secrets.token_bytes(32)


def password() -> str:
    return os.environ.get("APP_PASSWORD", "")


def enabled() -> bool:
    return bool(password())


def _key() -> bytes:
    secret = os.environ.get("SESSION_SECRET", "")
    return secret.encode() if secret else _FALLBACK_KEY


def sign(expiry: int) -> str:
    mac = hmac.new(_key(), str(expiry).encode(), hashlib.sha256).hexdigest()
    return f"{expiry}.{mac}"


def make_token(now: float | None = None) -> str:
    return sign(int((now or time.time()) + MAX_AGE))


def valid(token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    expiry, _ = token.split(".", 1)
    if not expiry.isdigit() or int(expiry) < (now or time.time()):
        return False
    return hmac.compare_digest(token, sign(int(expiry)))


def check_password(given: str) -> bool:
    return enabled() and hmac.compare_digest(given.encode(), password().encode())


def login_page(error: str = "") -> str:
    msg = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · AI Legislation Navigator</title>
<style>
:root {{ color-scheme: light dark; --bg:#f7f7f5; --fg:#1c1c1a; --muted:#5f5f5a; --card:#fff; --line:#d9d9d4; --accent:#1f4fd1; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#141413; --fg:#ececea; --muted:#a5a5a0; --card:#1d1d1b; --line:#33332f; --accent:#7ea2ff; }} }}
body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg); color:var(--fg);
       font:16px/1.5 system-ui, sans-serif; }}
form {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:28px; width:min(360px, calc(100vw - 32px)); }}
h1 {{ font-size:1.15rem; margin:0 0 4px; }} p {{ color:var(--muted); margin:0 0 18px; font-size:.92rem; }}
label {{ display:block; font-size:.9rem; margin-bottom:6px; }}
input {{ width:100%; box-sizing:border-box; padding:10px 12px; border-radius:8px; border:1px solid var(--line);
        background:transparent; color:inherit; font:inherit; }}
button {{ margin-top:14px; width:100%; padding:10px; border:0; border-radius:8px; background:var(--accent); color:#fff; font:inherit; cursor:pointer; }}
input:focus-visible, button:focus-visible {{ outline:3px solid var(--accent); outline-offset:2px; }}
.err {{ color:#c0392b; }}
</style></head>
<body><form method="post" action="/login">
<h1>AI Legislation Navigator</h1><p>Demo access. Enter the password you were given.</p>{msg}
<label for="pw">Password</label><input id="pw" name="password" type="password" autocomplete="current-password" required autofocus>
<button type="submit">Sign in</button></form></body></html>"""
