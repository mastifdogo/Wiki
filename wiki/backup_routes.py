"""Settings → Backups: where backups go (the folder mounted at /backup, or an
NFS export), Test, Back up now, and the backups on the export, which can be
downloaded for `wiki import`. There is one user, so whoever is signed in is
the admin; NFS has no password, so only a signed-in user may change it."""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.background import BackgroundTask

from . import backup, nfs_client
from .db import get_db
from .web import page_html

router = APIRouter()

_SAID = {
    "saved": "Saved. The next backup goes to the place below.",
}


def _number(v: str) -> object:
    v = (v or "").strip()
    return int(v) if v.isdigit() else v       # check_place says what is wrong with anything else


def _page(request: Request, con: sqlite3.Connection, status: int = 200, *, place: dict | None = None,
          errors: dict | None = None, notice: str = "", test: tuple | None = None,
          listing: list | None = None, list_error: str = ""):
    from . import status as st
    saved = backup.place(con)
    return page_html(request, "settings_backups.html", status, place=place or saved, saved=saved,
                     errors=errors or {}, notice=notice, test=test, listing=listing,
                     list_error=list_error, last=backup.last(), problem=backup.problem(saved),
                     where=backup.where(saved), folder=str(backup.backup_dir()),
                     st=st.report(con))


@router.get("/settings/backups")
def backups_page(request: Request, show: str = "", con: sqlite3.Connection = Depends(get_db)):
    listing, list_error = None, ""
    saved = backup.place(con)
    if show and saved["mode"] == "nfs" and not backup.problem(saved):
        try:
            listing = backup.list_nfs(saved)
        except nfs_client.NfsError as e:
            list_error = str(e)
    return _page(request, con, notice=_SAID.get(request.query_params.get("said", ""), ""),
                 listing=listing, list_error=list_error)


@router.post("/settings/backups")
def backups_save(request: Request, action: str = Form("save"), mode: str = Form("folder"),
                 server: str = Form(""), export: str = Form(""), directory: str = Form(""),
                 uid: str = Form("990"), gid: str = Form("990"), keep_days: str = Form("30"),
                 con: sqlite3.Connection = Depends(get_db)):
    place, errors = backup.check_place({
        "mode": mode, "server": server, "export": export, "directory": directory,
        "uid": _number(uid), "gid": _number(gid), "keep_days": _number(keep_days)})
    if errors:
        return _page(request, con, 422, place=place, errors=errors)
    if action == "test":
        return _page(request, con, place=place, test=backup.test_place(place))
    backup.save_place(con, place)
    return RedirectResponse("/settings/backups?said=saved", 303)


@router.post("/settings/backups/run")
def backups_run(request: Request, con: sqlite3.Connection = Depends(get_db)):
    try:
        where = backup.run()
        return _page(request, con, test=(True, f"Backed up to {where}."))
    except backup.BackupError as e:
        return _page(request, con, 502, test=(False, str(e)))


@router.get("/settings/backups/nfs/{name}")
def backups_fetch(request: Request, name: str, con: sqlite3.Connection = Depends(get_db)):
    """One backup from the export, downloaded to the browser, for `wiki import`."""
    saved = backup.place(con)
    if saved["mode"] != "nfs" or nfs_client.folder_time(name, [backup.NFS_PREFIX]) is None:
        return _page(request, con, 404, test=(False, "There is no such backup on the NFS export."))
    tmp = tempfile.mkdtemp(prefix="wiki-fetch-")
    try:
        archive = backup.fetch_nfs(saved, name, Path(tmp) / "copy")
    except (nfs_client.NfsError, backup.BackupError, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return _page(request, con, 502, test=(False, f"Could not fetch {name}: {e}"))
    return FileResponse(archive, media_type="application/gzip", filename=f"{name}.tar.gz",
                        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True))
