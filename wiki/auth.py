"""Single-user login: scrypt password, server-side sessions, origin check."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .db import now

COOKIE = "wiki_session"
SESSION_HOURS = 12
TRUSTED_DAYS = 180
MIN_PASSWORD = 4       # a four-digit code is allowed; wrong tries are limited (LoginThrottle)

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()
    return f"scrypt${_N}${_R}${_P}${b64(salt)}${b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, dk = stored.split("$")
        if kind != "scrypt":
            return False
        want = base64.b64decode(dk)
        got = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt),
            n=int(n), r=int(r), p=int(p), dklen=len(want),
        )
        return hmac.compare_digest(got, want)
    except (ValueError, TypeError):
        return False


def set_password(con: sqlite3.Connection, password: str, must_change: bool) -> None:
    con.execute(
        "INSERT INTO auth (id, password_hash, must_change, updated_at) VALUES (1, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash,"
        " must_change = excluded.must_change, updated_at = excluded.updated_at",
        (hash_password(password), int(must_change), now()),
    )
    con.commit()


def has_password(con: sqlite3.Connection) -> bool:
    row = con.execute("SELECT password_hash FROM auth WHERE id = 1").fetchone()
    return bool(row and row["password_hash"])


def clear_password(con: sqlite3.Connection) -> None:
    """Back to the first visit: no password, nobody signed in."""
    con.execute("DELETE FROM auth")
    con.execute("DELETE FROM sessions")
    con.commit()


def generate_password() -> str:
    return secrets.token_urlsafe(15)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def create_session(con: sqlite3.Connection, trusted: bool, user_agent: str) -> tuple[str, int]:
    """Returns the cookie value and its lifetime in seconds."""
    token = secrets.token_urlsafe(32)
    life = timedelta(days=TRUSTED_DAYS) if trusted else timedelta(hours=SESSION_HOURS)
    t = datetime.now(timezone.utc)
    con.execute("DELETE FROM sessions WHERE expires_at < ?", (_iso(t),))
    con.execute(
        "INSERT INTO sessions (token_hash, created_at, expires_at, trusted, user_agent)"
        " VALUES (?, ?, ?, ?, ?)",
        (_hash_token(token), _iso(t), _iso(t + life), int(trusted), user_agent[:200]),
    )
    con.commit()
    return token, int(life.total_seconds())


def session_valid(con: sqlite3.Connection, token: str | None) -> bool:
    if not token:
        return False
    row = con.execute(
        "SELECT expires_at FROM sessions WHERE token_hash = ?", (_hash_token(token),)
    ).fetchone()
    return bool(row) and row["expires_at"] > now()


def end_session(con: sqlite3.Connection, token: str | None) -> None:
    if token:
        con.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))
        con.commit()


def end_other_sessions(con: sqlite3.Connection, keep_token: str | None) -> None:
    con.execute(
        "DELETE FROM sessions WHERE token_hash != ?",
        (_hash_token(keep_token) if keep_token else "",),
    )
    con.commit()


def must_change(con: sqlite3.Connection) -> bool:
    row = con.execute("SELECT must_change FROM auth WHERE id = 1").fetchone()
    return bool(row and row["must_change"])


class LoginThrottle:
    """After 5 wrong passwords, refuse further tries for 5 minutes."""

    LIMIT, WINDOW = 5, 300

    def __init__(self) -> None:
        self._fails: list[float] = []
        self._lock = threading.Lock()

    def blocked(self) -> bool:
        with self._lock:
            cut = time.monotonic() - self.WINDOW
            self._fails = [t for t in self._fails if t > cut]
            return len(self._fails) >= self.LIMIT

    def fail(self) -> None:
        with self._lock:
            self._fails.append(time.monotonic())

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()


def same_origin(headers, host: str) -> bool:
    """For requests that change something: the browser must say the request
    comes from this site. Stops other sites posting with our cookie."""
    for name in ("origin", "referer"):
        value = headers.get(name)
        if value:
            return urlsplit(value).netloc == host
    return headers.get("sec-fetch-site") == "same-origin"
