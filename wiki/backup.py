"""Backups, export and import: the database and the media, never secrets.

An archive holds a consistent copy of the database, the media directory and
a manifest. The environment file, the DMS token, the API key and the
certificate authority's key are outside the data directory and are never
read here.

Backups go to one place: an NFS export chosen on the Settings page (table
backup_place), which the wiki writes to itself over NFSv4.2 (nfs_client.py,
a port of Ledger's), so nothing has to be mounted on the Proxmox host. Until
one is chosen no backup is made, and the Settings page and `wiki doctor` say
so. On the export each backup is a folder, wiki-YYYY-MM-DD_HH-MM-SS±ZZZZ,
holding wiki-backup.tar.gz, the archive `wiki import` takes."""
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

from . import __version__, nfs_client
from .config import get_settings
from .db import connect, now

NFS_PREFIX = "wiki"                 # the folders on an NFS export: wiki-2026-12-13_02-15-00+0000
NFS_ARCHIVE = "wiki-backup.tar.gz"  # the one file in each of them


class BackupError(Exception):
    pass


# ---------------------------------------------------------------- where backups go

def place(con: sqlite3.Connection | None = None) -> dict:
    """The NFS export backups go to. Empty server and export: not set up yet."""
    own = con is None
    con = con or connect()
    try:
        row = con.execute("SELECT * FROM backup_place WHERE id = 1").fetchone()
    except sqlite3.OperationalError:            # before the migration has run
        row = None
    finally:
        if own:
            con.close()
    if not row:
        return {"mode": "nfs", "server": "", "export": "", "directory": "wiki",
                "uid": 990, "gid": 990, "keep_days": 30}
    return {k: row[k] for k in ("mode", "server", "export", "directory", "uid", "gid", "keep_days")}


def check_place(form: dict) -> tuple[dict, dict[str, str]]:
    """Tidies and checks the Settings form. Returns the place and {field: problem}."""
    t, errors = nfs_client.check_target(form.get("server", ""), form.get("export", ""),
                                        form.get("directory", ""), form.get("uid", 990),
                                        form.get("gid", 990), form.get("keep_days", 30))
    return {"mode": "nfs", "server": t.server, "export": t.export, "directory": t.directory,
            "uid": t.uid, "gid": t.gid, "keep_days": t.keep_days}, errors


def save_place(con: sqlite3.Connection, p: dict) -> None:
    con.execute(
        "INSERT INTO backup_place (id, mode, server, export, directory, uid, gid, keep_days, updated_at)"
        " VALUES (1, :mode, :server, :export, :directory, :uid, :gid, :keep_days, :at)"
        " ON CONFLICT(id) DO UPDATE SET mode = excluded.mode, server = excluded.server,"
        " export = excluded.export, directory = excluded.directory, uid = excluded.uid,"
        " gid = excluded.gid, keep_days = excluded.keep_days, updated_at = excluded.updated_at",
        {**{k: p[k] for k in ("mode", "server", "export", "directory", "uid", "gid", "keep_days")},
         "at": now()})
    con.commit()


def target(p: dict) -> nfs_client.Target:
    return nfs_client.Target(p["server"], p["export"], p["directory"], int(p["uid"]),
                             int(p["gid"]), keep_days=int(p["keep_days"]))


NOT_SET_UP = ("Backups are not set up, so none are being made. Choose an NFS export"
              " on Settings → Backups.")


def configured(p: dict | None = None) -> bool:
    """Whether an NFS export has been chosen at all."""
    p = p or place()
    return bool(p["server"] and p["export"])


def where(p: dict | None = None) -> str:
    """Where backups go, for a person: server:/export/folder, or 'nowhere yet'."""
    p = p or place()
    return nfs_client.label(target(p)) if configured(p) else "nowhere yet"


def problem(p: dict | None = None) -> str:
    """Why a backup cannot be made right now, or ''. Shown on the Settings page."""
    p = p or place()
    if not configured(p):
        return NOT_SET_UP
    _, errors = check_place(p)
    if errors:
        return "The NFS export is not set up: " + "; ".join(f"{k} {v}" for k, v in errors.items()) + "."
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


def run() -> str:
    """The nightly backup, to the NFS export. Returns where it went
    (server:/export/folder/name). Never writes anywhere else."""
    p = place()
    why = problem(p)
    if why:
        _record(False, why)
        raise BackupError(why)
    return _run_nfs(p)


def _run_nfs(p: dict) -> str:
    t = target(p)
    folder = nfs_client.backup_folder_name(NFS_PREFIX)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            archive = write_archive(Path(tmp) / NFS_ARCHIVE)
            nfs_client.save_backup(t, folder, [(str(archive), NFS_ARCHIVE)], prefixes=[NFS_PREFIX])
    except (OSError, sqlite3.Error, BackupError, nfs_client.NfsError) as e:
        _record(False, f"The backup to {nfs_client.label(t)} failed: {e}")
        raise BackupError(f"The backup to {nfs_client.label(t)} failed: {e}")
    _record(True, f"Backed up to {nfs_client.label(t)}/{folder}.")
    return f"{nfs_client.label(t)}/{folder}"


def test_place(p: dict) -> tuple[bool, str]:
    """The Settings page's Test button."""
    ok, message, _free = nfs_client.test_target(target(p), app="The wiki")
    return ok, message


def list_nfs(p: dict) -> list[dict]:
    """The newest backups on the export, newest first."""
    return nfs_client.list_backups(target(p), prefixes=[NFS_PREFIX], limit=20)


def fetch_nfs(p: dict, name: str, dest: Path) -> Path:
    """Copies one backup from the export into dest; returns its archive."""
    nfs_client.fetch_backup(target(p), name, str(dest), prefixes=[NFS_PREFIX])
    archive = dest / NFS_ARCHIVE
    if not archive.is_file():
        raise BackupError(f"{name} on the export holds no {NFS_ARCHIVE}.")
    return archive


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
