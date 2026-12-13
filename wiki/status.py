"""What the Settings page and `wiki doctor` report about this machine."""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import sqlite3
import ssl
from datetime import datetime, timezone
from pathlib import Path

from . import backup, updates
from .config import get_settings


def ca_file() -> Path:
    return Path(os.environ.get("WIKI_CA_FILE", "/etc/wiki/wiki-ca.crt"))


def fingerprint(pem: str) -> str:
    """SHA-256 of a certificate, as openssl prints it: AA:BB:…"""
    body = pem.split("-----BEGIN CERTIFICATE-----")[1].split("-----END CERTIFICATE-----")[0]
    digest = hashlib.sha256(base64.b64decode("".join(body.split()))).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def ca_fingerprint() -> str:
    try:
        return fingerprint(ca_file().read_text())
    except (OSError, IndexError, ValueError):
        return ""


def ca_expires() -> datetime | None:
    """When the wiki's root certificate stops being valid."""
    try:
        info = ssl._ssl._test_decode_cert(str(ca_file()))  # the standard library's own decoder
        return datetime.fromtimestamp(ssl.cert_time_to_seconds(info["notAfter"]), timezone.utc)
    except Exception:
        return None


def free_bytes(path: Path) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def owner(path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        return ""
    return f"{st.st_uid}:{st.st_gid}"


def tls_names() -> list[str]:
    return [n for n in os.environ.get("TLS_NAMES", "").replace(",", " ").split() if n]


def report(con: sqlite3.Connection) -> dict:
    from .extract import imports
    s = get_settings()
    waiting = con.execute("SELECT COUNT(*) FROM recipe_imports WHERE status IN"
                          " ('queued', 'waiting', 'reading')").fetchone()[0]
    return {
        "media_dir": str(s.media_dir),
        # Made when the first photo arrives if it is not there yet.
        "media_writable": os.access(s.media_dir if s.media_dir.exists() else s.media_dir.parent, os.W_OK),
        "free_data": free_bytes(s.data_dir), "free_backup": free_bytes(backup.backup_dir()),
        "backup_owner": owner(backup.backup_dir()), "uid": os.getuid(),
        "queue": waiting, "spent": imports.spent_this_month(con), "cap": s.spend_cap_usd,
        "ca_expires": ca_expires(),
        "version": updates.installed_version(),
        "data_dir": str(s.data_dir), "data_writable": os.access(s.data_dir, os.W_OK),
        "api_key_set": bool(s.anthropic_api_key),
        "backup_dir": backup.where(backup.place(con)), "backup_problem": backup.problem(backup.place(con)),
        "backup_mode": backup.place(con)["mode"],
        "backup_last": backup.last(),
        "ca_fingerprint": ca_fingerprint(), "tls_names": tls_names(),
        "update": updates.status(), "updates_available": updates.available(),
        "pages": con.execute("SELECT COUNT(*) FROM pages").fetchone()[0],
        "recipes": con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0],
    }
