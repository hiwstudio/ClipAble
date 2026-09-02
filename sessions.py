"""Signed, stateless login sessions.

Basic Auth is why the site kept logging people out: it has no "remember me" -
mobile browsers routinely drop it on backgrounding or between tabs, and there was
never a persistent credential to begin with, just a per-tab browser cache. A signed
cookie with a real expiry is the actual fix; Basic Auth stays supported in the
middleware only as a fallback for curl/API use.

Stateless by design: the cookie carries the username, an expiry, and an HMAC over
both. No session table, no server-side store to prune. The signing key must survive
a restart or every deploy would silently log everyone out - that is the whole
failure this replaces - so it is generated once and kept on disk, never in git.
"""
import base64
import hashlib
import hmac
import os
import time
from pathlib import Path

SECRET_FILE = Path(__file__).parent / ".session_secret"
SESSION_DAYS = 60          # the number the user actually asked for
COOKIE_NAME = "clipable_session"


def _secret():
    if not SECRET_FILE.exists():
        SECRET_FILE.write_bytes(os.urandom(32))
    return SECRET_FILE.read_bytes()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_cookie(username: str) -> str:
    expires = int(time.time()) + SESSION_DAYS * 86400
    payload = f"{username}.{expires}".encode()
    sig = hmac.new(_secret(), payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(sig)}"


def read_cookie(value: str) -> str | None:
    """Return the username if the cookie is valid and unexpired, else None."""
    if not value or "." not in value:
        return None
    try:
        payload_b64, sig_b64 = value.rsplit(".", 1)
        payload = _unb64(payload_b64)
        sig = _unb64(sig_b64)
    except Exception:
        return None
    expected = hmac.new(_secret(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        username, expires = payload.decode().rsplit(".", 1)
    except ValueError:
        return None
    if int(expires) < time.time():
        return None
    return username
