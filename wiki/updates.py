"""The Updates page's side of updating: the wiki only asks.

It writes request files into a directory it owns and reads the status the
root updater leaves. It never names what to install."""
from __future__ import annotations

import json
import os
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
            ("state", "message", "current", "latest", "installed", "started_at", "finished_at")}


def view() -> dict:
    st = status()
    checked = (st.get("finished_at") or st.get("started_at") or "")[:16].replace("T", " ")
    return {"available": available(), "installed": installed_version(), "auto": auto_on(),
            "status": st, "checked": checked + " UTC" if checked else "",
            "pending": (config_dir() / "run-now").exists()}
