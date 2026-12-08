"""What the Settings page and `wiki doctor` report about this machine."""
from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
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


def tls_names() -> list[str]:
    return [n for n in os.environ.get("TLS_NAMES", "").replace(",", " ").split() if n]


def report(con: sqlite3.Connection) -> dict:
    s = get_settings()
    return {
        "version": updates.installed_version(),
        "data_dir": str(s.data_dir), "data_writable": os.access(s.data_dir, os.W_OK),
        "api_key_set": bool(s.anthropic_api_key),
        "backup_dir": str(backup.backup_dir()), "backup_problem": backup.problem(),
        "backup_last": backup.last(),
        "ca_fingerprint": ca_fingerprint(), "tls_names": tls_names(),
        "update": updates.status(), "updates_available": updates.available(),
        "pages": con.execute("SELECT COUNT(*) FROM pages").fetchone()[0],
        "recipes": con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0],
    }
