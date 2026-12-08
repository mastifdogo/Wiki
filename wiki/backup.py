"""Backups, export and import: the database and the media, never secrets.

An archive holds a consistent copy of the database, the media directory and
a manifest. The environment file, the DocWiki token, the API key and the
certificate authority's key are outside the data directory and are never
read here."""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .config import get_settings
from .db import now

PREFIX = "wiki-backup-"


class BackupError(Exception):
    pass


def backup_dir() -> Path:
    return Path(os.environ.get("WIKI_BACKUP_DIR", "/backup"))


def keep_count() -> int:
    try:
        return max(1, int(os.environ.get("WIKI_BACKUP_KEEP", "14")))
    except ValueError:
        return 14


def problem() -> str:
    """Why a backup cannot be made right now, or ''. Shown on the Settings page."""
    d = backup_dir()
    if not d.is_dir():
        return (f"{d} does not exist, so no backups are being made. Mount a folder from"
                " the Proxmox host (or your NAS) there; see the docs.")
    if not os.environ.get("WIKI_BACKUP_ANY_DIR") and not os.path.ismount(d):
        return (f"{d} is a plain folder on the container's own disk, not a mount, so no"
                " backups are being made. A backup there would be lost with the container.")
    if not os.access(d, os.W_OK):
        uid = os.getuid()
        return (f"{d} cannot be written by the wiki (user {uid}). On the Proxmox host:"
                f" chown {100000 + uid}:{100000 + uid} on the mounted folder, or map the"
                " user on the NAS.")
    return ""


def snapshot_db(target: Path) -> None:
    """A consistent copy of the database, safe while the wiki is running."""
    settings = get_settings()
    target.unlink(missing_ok=True)
    src = sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def write_archive(target: Path) -> Path:
    """Write one archive to target (a .tar.gz path)."""
    settings = get_settings()
    if not settings.db_path.is_file():
        raise BackupError("There is no database yet.")
    part = target.with_name(target.name + ".part")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "wiki.db"
        snapshot_db(copy)
        manifest = json.dumps({"format": 1, "version": __version__, "created_at": now()}).encode()
        with tarfile.open(part, "w:gz") as tar:
            info = tarfile.TarInfo("MANIFEST.json")
            info.size, info.mtime = len(manifest), int(datetime.now(timezone.utc).timestamp())
            tar.addfile(info, io.BytesIO(manifest))
            tar.add(copy, "wiki.db")
            if settings.media_dir.is_dir():
                tar.add(settings.media_dir, "media")
    os.replace(part, target)
    return target


def _record(ok: bool, message: str) -> None:
    path = get_settings().data_dir / "backup-status.json"
    try:
        path.write_text(json.dumps({"ok": ok, "message": message, "at": now()}))
    except OSError:
        pass


def last() -> dict:
    try:
        data = json.loads((get_settings().data_dir / "backup-status.json").read_text())
        return {"ok": bool(data.get("ok")), "message": str(data.get("message", ""))[:300],
                "at": str(data.get("at", ""))[:20]}
    except (OSError, ValueError):
        return {}


def run() -> Path:
    """The nightly backup. Never writes anywhere but the backup directory."""
    why = problem()
    if why:
        _record(False, why)
        raise BackupError(why)
    d = backup_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        path = write_archive(d / f"{PREFIX}{stamp}.tar.gz")
        old = sorted(d.glob(PREFIX + "*.tar.gz"))[:-keep_count()]
        for f in old:
            f.unlink(missing_ok=True)
    except (OSError, sqlite3.Error, BackupError) as e:
        _record(False, f"The backup failed: {e}")
        raise BackupError(f"The backup failed: {e}")
    _record(True, f"Backed up to {path.name}.")
    return path


def restore(archive: Path, replace: bool = False) -> None:
    """Put an archive's database and media in place. Stop the wiki first."""
    settings = get_settings()
    if not archive.is_file():
        raise BackupError(f"{archive} does not exist.")
    has_data = settings.db_path.is_file() and settings.db_path.stat().st_size > 0
    if has_data and not replace:
        raise BackupError("This wiki already has a database. Pass --replace to overwrite it"
                          " and its media with the archive.")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            names = tar.getnames()
            if "MANIFEST.json" not in names or "wiki.db" not in names:
                raise BackupError("That file is not a wiki backup.")
            tar.extractall(tmp, filter="data")     # refuses links and paths outside tmp
        manifest = json.loads((Path(tmp) / "MANIFEST.json").read_text())
        if manifest.get("format") != 1:
            raise BackupError("That backup was made by a newer wiki than this one.")
        for suffix in ("", "-wal", "-shm"):
            Path(str(settings.db_path) + suffix).unlink(missing_ok=True)
        shutil.move(str(Path(tmp) / "wiki.db"), settings.db_path)
        if settings.media_dir.exists():
            shutil.rmtree(settings.media_dir)
        if (Path(tmp) / "media").is_dir():
            shutil.move(str(Path(tmp) / "media"), settings.media_dir)
