"""The connection to DocWiki: where its address, token and root certificate
are kept, the setup steps, and what each kind of failure means.

Three failures are kept apart everywhere: the certificate is not trusted,
the token was rejected, DocWiki cannot be reached. Certificates are always
checked, against the saved root plus the system's store; there is no switch
for that, here or in the tests."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import ssl
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from ..db import now
from ..status import fingerprint
from .docwiki_client import DocWiki, DocWikiError

CA_PORT = 80            # DocWiki serves /ca.crt on plain HTTP, and nothing else there
TOKEN_COMMAND = "docwiki api-token create wiki"
PAUSE_MINUTES = 5       # after a 429: DocWiki refuses an address for five minutes


# ---------------------------------------------------------------- where it is kept

def conn_dir() -> Path:
    """Owned by the wiki's user and closed to everyone else (0700)."""
    return Path(os.environ.get("WIKI_DOCWIKI_DIR", "/etc/wiki/docwiki"))


def connect_file() -> Path:
    return conn_dir() / "connect.env"


def ca_path() -> Path:
    return Path(os.environ.get("DOCWIKI_CA", "").strip() or conn_dir() / "docwiki-ca.crt")


@dataclass(frozen=True)
class Config:
    url: str
    token: str = field(repr=False)      # never in a repr, a log line or a page

    def __repr__(self) -> str:
        return f"Config(url={self.url!r})"


def config() -> Config | None:
    """The saved connection, read each time so that connecting takes effect at
    once in the web server, the worker and the command line alike."""
    values = {}
    try:
        for line in connect_file().read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip()
    except OSError:
        pass
    url = values.get("DOCWIKI_URL") or os.environ.get("DOCWIKI_URL", "").strip()
    token = values.get("DOCWIKI_TOKEN") or os.environ.get("DOCWIKI_TOKEN", "").strip()
    return Config(url.rstrip("/"), token) if url and token else None


# ---------------------------------------------------------------- what went wrong

@dataclass
class Problem:
    kind: str               # not_connected | certificate | token | unreachable | later | refused | other
    title: str
    message: str
    causes: list[str] = field(default_factory=list)   # for a certificate: what to check, in order
    retry: bool = False     # the same request may work later without anyone doing anything
    http: int = 0           # the status DocWiki answered with, 0 if it did not answer


class Unavailable(Exception):
    def __init__(self, problem: Problem):
        super().__init__(problem.title)
        self.problem = problem


NOT_CONNECTED = Problem("not_connected", "DocWiki is not connected",
                        "Connect it on the Settings page, or with `wiki connect` on the wiki's console.")


def certificate_causes(detail: str = "", served_fingerprint: str = "") -> list[str]:
    """The docwiki-api skill's causes, in the order to check them. What this
    wiki could find out by itself is said first in the cause it belongs to."""
    ca = ca_path()
    try:
        trusted = fingerprint(ca.read_text())
    except (OSError, IndexError, ValueError):
        trusted = ""
    one = f"The saved root certificate ({ca}) is missing or out of date."
    if not trusted:
        one = f"FOUND: the saved root certificate ({ca}) is missing or cannot be read. Connect again."
    two = ("DocWiki was rebuilt and has a new root certificate (`tls.root_sha256` in its status changed)."
           " Connect again, and confirm the new fingerprint against `docwiki doctor`.")
    if served_fingerprint and trusted and served_fingerprint != trusted:
        two = ("FOUND: DocWiki now serves a different root certificate. It was probably rebuilt."
               f" This wiki trusts {trusted}; DocWiki's /ca.crt is now {served_fingerprint}."
               " Connect again, and confirm the new fingerprint against `docwiki doctor`"
               " on DocWiki's console before trusting it.")
    three = ("The address is a name or IP the certificate does not cover."
             " On the DocWiki machine: `docwiki tls add-name <name>`.")
    if re.search(r"hostname mismatch|ip address mismatch|doesn't match|not valid for", detail, re.I):
        three = "FOUND: " + three[0].lower() + three[1:]
    four = "This wiki's clock is badly wrong (`date` on its console)."
    if re.search(r"not yet valid|has expired", detail, re.I):
        four = "POSSIBLE: " + four[0].lower() + four[1:] + f" The check said: {detail}."
    return [one, two, three, four]


def explain(exc: DocWikiError, cfg: Config | None = None, deep: bool = False) -> Problem:
    """`deep` also fetches DocWiki's public /ca.crt to see whether its root changed."""
    problem = _explain(exc, cfg, deep)
    problem.http = exc.status
    return problem


def _explain(exc: DocWikiError, cfg: Config | None, deep: bool) -> Problem:
    if exc.certificate_problem:
        served = ""
        if deep and cfg:
            try:
                served = fingerprint(fetch_root(cfg.url))
            except Unavailable:
                pass
        return Problem("certificate", "DocWiki's certificate is not trusted",
                       "DocWiki answered, but this wiki does not trust its certificate, so nothing was"
                       f" sent to it ({exc.detail}). Check these in order:",
                       certificate_causes(exc.detail, served))
    if exc.setup_problem:
        return Problem("other", "The DocWiki connection is not set up correctly", exc.detail)
    if exc.status == 401:
        return Problem("token", "DocWiki rejected the token",
                       "DocWiki answered, and its certificate is trusted, but it does not accept this wiki's"
                       " token (it may have been revoked). The wiki has stopped asking. Create a new token on"
                       f" the DocWiki machine with `{TOKEN_COMMAND}` and connect again.")
    if exc.status == 403:
        return Problem("refused", "DocWiki does not allow this with the wiki's token",
                       f"DocWiki answered 403: {exc.detail}. A read-only token cannot ask questions or"
                       " request summaries.")
    if exc.status == 429:
        return Problem("later", "DocWiki asks to try again later",
                       "DocWiki is refusing requests from this wiki for a few minutes (429), which it does"
                       f" after repeated bad tokens. The wiki waits {PAUSE_MINUTES} minutes before asking again.",
                       retry=True)
    if exc.status == 503:
        return Problem("later", "DocWiki cannot do that right now",
                       f"DocWiki answered 503: {exc.detail or 'temporarily unavailable'}. Try again later.",
                       retry=True)
    if exc.status == 0:
        return Problem("unreachable", "DocWiki cannot be reached",
                       f"No answer from {cfg.url if cfg else 'DocWiki'} ({exc.detail}). It may be switched"
                       " off, or the network or the address is wrong. This is not a certificate or a token"
                       " problem.", retry=True)
    return Problem("other", f"DocWiki answered {exc.status}", exc.detail, retry=exc.retry_later)


# ---------------------------------------------------------------- small state

def get_state(con: sqlite3.Connection, key: str, default=None):
    row = con.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    try:
        return json.loads(row["value"]) if row else default
    except ValueError:
        return default


def set_state(con: sqlite3.Connection, key: str, value) -> None:
    con.execute("INSERT INTO state (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))
    con.commit()


def _clear(con: sqlite3.Connection, *keys: str) -> None:
    con.executemany("DELETE FROM state WHERE key = ?", [(k,) for k in keys])
    con.commit()


def blocked(con: sqlite3.Connection) -> Problem | None:
    """Set after a 401 (until someone connects or checks again) and after a
    429 (for a few minutes): while it stands, DocWiki is not asked at all."""
    b = get_state(con, "docwiki.blocked")
    if not b:
        return None
    if b.get("until") and b["until"] <= now():
        _clear(con, "docwiki.blocked")
        return None
    return Problem(b["kind"], b["title"], b["message"], retry=b["kind"] == "later")


# ---------------------------------------------------------------- calling DocWiki

def client(timeout: float = 30.0) -> DocWiki:
    cfg = config()
    if cfg is None:
        raise Unavailable(NOT_CONNECTED)
    try:
        return DocWiki(cfg.url, cfg.token, timeout=timeout, ca=ca_path() if ca_path().exists() else None)
    except DocWikiError as exc:
        raise Unavailable(explain(exc, cfg)) from None


def call(con: sqlite3.Connection, fn, *, timeout: float = 30.0, deep: bool = False):
    """fn(client), once. Never retried here: on 401 the wiki stops asking until
    the owner acts; on 429 it waits. Raises Unavailable with what to show."""
    stop = blocked(con)
    if stop:
        raise Unavailable(stop)
    dw = client(timeout)
    try:
        return fn(dw)
    except DocWikiError as exc:
        problem = explain(exc, config(), deep)
        if problem.kind == "token":
            set_state(con, "docwiki.blocked", {"kind": "token", "title": problem.title,
                                               "message": problem.message, "until": ""})
        elif exc.status == 429:
            until = (datetime.now(timezone.utc) + timedelta(minutes=PAUSE_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
            set_state(con, "docwiki.blocked", {"kind": "later", "title": problem.title,
                                               "message": problem.message, "until": until})
        raise Unavailable(problem) from None


def status(con: sqlite3.Connection, max_age: int = 60, deep: bool = False) -> dict:
    """DocWiki's /status, asked at most once a minute (free and fast, but a
    page with twenty scans should not ask twenty times)."""
    kept = get_state(con, "docwiki.status")
    if kept and max_age and kept.get("at", "") > (
            datetime.now(timezone.utc) - timedelta(seconds=max_age)).strftime("%Y-%m-%dT%H:%M:%SZ"):
        return kept["status"]
    st = call(con, lambda dw: dw.status(), timeout=15, deep=deep)
    set_state(con, "docwiki.status", {"at": now(), "status": st})
    return st


def root_changed(st: dict) -> str:
    """Words to show when DocWiki's status names a root other than the saved one."""
    try:
        trusted = fingerprint(ca_path().read_text())
    except (OSError, IndexError, ValueError):
        return ""
    reported = str((st.get("tls") or {}).get("root_sha256") or "").upper()
    if reported and reported != trusted:
        return (f"DocWiki reports a different root certificate ({reported}) from the one this wiki trusts"
                f" ({trusted}). Connect again and confirm the new fingerprint against `docwiki doctor`.")
    return ""


# ---------------------------------------------------------------- setting it up

def normalise_address(text: str) -> str:
    """https://name[:port], nothing else. Raises ValueError with words to show."""
    text = text.strip()
    if text.lower().startswith("http://"):
        raise ValueError("DocWiki answers only over https. Use https://<its name>, for example https://dms.lan")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError("That is not an https address. Example: https://dms.lan")
    if parts.username or parts.password or parts.path.strip("/") or parts.query or parts.fragment:
        raise ValueError("Give only the address, like https://dms.lan, with no path or login in it.")
    try:
        parts.port
    except ValueError:
        raise ValueError("That address has a port that is not a number.") from None
    if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", parts.netloc) or parts.netloc.endswith(":"):
        raise ValueError("That address has characters a host name cannot have.")
    return f"https://{parts.netloc.lower()}"


def root_url(url: str) -> str:
    host = urlsplit(url).hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}/ca.crt" if CA_PORT == 80 else f"http://{host}:{CA_PORT}/ca.crt"


def fetch_root(url: str) -> str:
    """DocWiki's public root certificate, over plain HTTP as the skill says.
    Fetched this way it proves nothing: the owner must compare its fingerprint
    with DocWiki's console before it is trusted. No token is sent."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    try:
        with opener.open(root_url(url), timeout=10) as res:
            raw = res.read(65536).decode("ascii", "replace")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise Unavailable(Problem(
            "unreachable", "DocWiki's root certificate could not be fetched",
            f"No certificate at {root_url(url)} ({getattr(exc, 'reason', exc)}). Check the address, and that"
            " DocWiki is running.", retry=True)) from None
    found = re.search(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", raw, re.S)
    try:
        pem = found.group(0) + "\n"
        ssl.create_default_context().load_verify_locations(cadata=pem)
        fingerprint(pem)
    except (AttributeError, ssl.SSLError, ValueError, IndexError):
        raise Unavailable(Problem("other", "That is not a certificate",
                                  f"{root_url(url)} did not answer with a certificate. Is this DocWiki's"
                                  " address?")) from None
    return pem


def _write(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def connect(con: sqlite3.Connection, url: str, pem: str, token: str) -> dict:
    """The last step: with a root the owner has confirmed and a token, ask
    DocWiki for its status. Only when that works is anything saved. Returns
    the status; raises Unavailable (and saves nothing) otherwise."""
    token = token.strip()
    if not token or any(c.isspace() for c in token):
        raise Unavailable(Problem("other", "No token given", f"Create one on the DocWiki machine with"
                                  f" `{TOKEN_COMMAND}` and paste it here."))
    cfg = Config(url, token)
    conn_dir().mkdir(parents=True, exist_ok=True)
    fd, trial = tempfile.mkstemp(dir=conn_dir(), prefix=".trial-", suffix=".crt")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(pem)
        try:
            st = DocWiki(url, token, timeout=15, ca=trial).status()
        except DocWikiError as exc:
            problem = explain(exc, cfg)
            if problem.kind == "certificate":       # judged against the root just confirmed, not the old one
                problem.causes = [
                    "The address is a name or IP the certificate does not cover. On the DocWiki machine:"
                    " `docwiki tls add-name <name>`, or use a name it covers.",
                    "The certificate fetched from /ca.crt is not the one DocWiki's HTTPS side uses (is"
                    " something else answering on port 80 at that address?).",
                    "This wiki's clock is badly wrong (`date` on its console)."]
            raise Unavailable(problem) from None
    finally:
        Path(trial).unlink(missing_ok=True)
    _write(ca_path(), pem, 0o644)
    _write(connect_file(), f"# Written by `wiki connect`. Only the wiki's user may read this.\n"
                           f"DOCWIKI_URL={url}\nDOCWIKI_TOKEN={token}\n", 0o600)
    _clear(con, "docwiki.blocked", "docwiki.pending")
    set_state(con, "docwiki.status", {"at": now(), "status": st})
    return st


def disconnect(con: sqlite3.Connection) -> None:
    """Forgets the address and token. The mirror of titles stays."""
    connect_file().unlink(missing_ok=True)
    _clear(con, "docwiki.blocked", "docwiki.status", "docwiki.pending")
