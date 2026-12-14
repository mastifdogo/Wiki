"""The Updates page's side of updating: the wiki only asks.

It writes request files into a directory it owns and reads the status the
root updater leaves. It never names what to install."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import __version__
from .config import get_settings


def config_dir() -> Path:
    return Path(os.environ.get("WIKI_UPDATE_CONFIG", str(get_settings().data_dir / "update-config")))


def status_dir() -> Path:
    return Path(os.environ.get("WIKI_UPDATE_STATUS", str(get_settings().data_dir / "update-status")))


def installed_version() -> str:
    path = Path(os.environ.get("WIKI_VERSION_FILE", "/usr/local/lib/wiki/VERSION"))
    try:
        return path.read_text().strip()[:40] or __version__
    except OSError:
        return __version__


def available() -> bool:
    return config_dir().is_dir() and os.access(config_dir(), os.W_OK)


def ask_for_check() -> None:
    (config_dir() / "run-now").touch()


# What a GitHub token looks like (classic ghp_..., fine-grained github_pat_...).
TOKEN_RE = re.compile(r"[A-Za-z0-9_]{20,255}")


def save_token(token: str) -> None:
    """Hand a GitHub token (or "clear") to the updater, which moves it into a
    root-only file and checks for updates with it. Needed once the repository
    is private. The wiki never keeps it and can't read it back."""
    token = token.strip()
    if token != "clear" and not TOKEN_RE.fullmatch(token):
        raise ValueError("That doesn't look like a GitHub token (github_pat_… or ghp_…). Nothing was saved.")
    path = config_dir() / "github-token"
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")


def token_state() -> str:
    """"pending" while the updater hasn't taken a saved token, else what it last said: "saved", "none" or ""."""
    if (config_dir() / "github-token").exists():
        return "pending"
    return status().get("token", "")


def set_auto(on: bool) -> None:
    path = config_dir() / "auto"
    if on:
        path.write_text("on")
    else:
        path.unlink(missing_ok=True)


def auto_on() -> bool:
    try:
        return (config_dir() / "auto").read_text()[:8] == "on"
    except OSError:
        return False


def status() -> dict:
    """What the updater last said. Its words are shown as text, never as HTML."""
    try:
        data = json.loads((status_dir() / "status.json").read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: str(data.get(k, ""))[:300] for k in
            ("state", "message", "current", "latest", "installed", "started_at", "finished_at", "token")}


def view() -> dict:
    st = status()
    checked = (st.get("finished_at") or st.get("started_at") or "")[:16].replace("T", " ")
    return {"available": available(), "installed": installed_version(), "auto": auto_on(),
            "status": st, "checked": checked + " UTC" if checked else "",
            "pending": (config_dir() / "run-now").exists() or (config_dir() / "github-token").exists(),
            "token": token_state()}
