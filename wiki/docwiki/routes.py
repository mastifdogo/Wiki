"""Pages about DocWiki's documents, and the Settings steps that connect it.

The browser never gets the token or a DocWiki address that needs it: scans
and files are fetched here and passed on, and never kept."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from ..db import get_db
from ..status import fingerprint
from ..web import page_html
from . import connection, documents, mirror
from .connection import Unavailable

router = APIRouter()

INLINE = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png",
          "image/tiff": ".tiff", "image/heic": ".heic"}


# ---------------------------------------------------------------- documents

@router.get("/docs")
def doc_list(request: Request, tag: str = "", q: str = "", con: sqlite3.Connection = Depends(get_db)):
    return page_html(request, "doc_list.html", docs=mirror.listing(con, tag=tag, words=q), tag=tag, q=q,
                     tags=mirror.tags(con), total=mirror.count(con),
                     connected=connection.config() is not None, sync=mirror.last_sync(con))


@router.get("/docs/pick")
def doc_pick(request: Request, q: str = "", con: sqlite3.Connection = Depends(get_db)):
    """The editor's "insert a document" list: the same search as the search box."""
    results, problem, titles_only = documents.search(con, q, limit=10) if q.strip() else ([], None, False)
    return page_html(request, "_doc_pick.html", q=q, results=results, problem=problem,
                     titles_only=titles_only, connected=connection.config() is not None)


@router.get("/doc/{doc_id}")
def doc_view(request: Request, doc_id: int, con: sqlite3.Connection = Depends(get_db)):
    cfg = connection.config()
    known, doc, problem, nas = mirror.get(con, doc_id), None, None, None
    try:
        doc = documents.load(con, doc_id)
        try:
            nas = (connection.status(con).get("nas") or {})
        except Unavailable:
            nas = None
    except Unavailable as exc:
        problem = exc.problem
    missing = problem is not None and problem.http == 404
    web = ""
    link = ((doc or {}).get("links") or {}).get("web") or (known or {}).get("web") or ""
    if cfg and link.startswith("/") and not link.startswith("//"):
        web = cfg.url + link            # DocWiki's own page: its login, not the token
    return page_html(
        request, "doc_view.html", 404 if missing and not known else 200,
        doc_id=doc_id, doc=doc, known=known, problem=None if missing else problem, missing=missing,
        nas_away=bool(nas is not None and nas.get("ok") is False), nas_reason=(nas or {}).get("reason", ""),
        web=web, backlinks=documents.backlinks(con, doc_id), mark=documents.mark_unread)


def _pass_on(con: sqlite3.Connection, path: str, name: str, images_only: bool = False) -> Response:
    try:
        data, kind = connection.call(con, lambda dw: dw.fetch(path), timeout=120)
    except Unavailable as exc:
        p = exc.problem
        if p.http == 503:
            return PlainTextResponse("File temporarily unavailable: DocWiki's storage is away."
                                     " The document's text is still there. Nothing is kept in its place.", 503)
        if p.http == 404:
            return PlainTextResponse("DocWiki has no such file (yet).", 404)
        return PlainTextResponse(f"{p.title}. {p.message}", 502)
    kind = kind.split(";")[0].strip().lower()
    if images_only and kind != "image/jpeg":
        return PlainTextResponse("DocWiki did not answer with a picture.", 502)
    if kind in INLINE:
        headers = {"Content-Disposition": f'inline; filename="{name}{INLINE[kind]}"'}
    else:                               # anything else is only ever downloaded, never shown as a page
        kind, headers = "application/octet-stream", {"Content-Disposition": f'attachment; filename="{name}"'}
    return Response(data, media_type=kind, headers=headers)


@router.get("/doc/{doc_id}/page/{page_no}/image")
def doc_page_image(doc_id: int, page_no: int, con: sqlite3.Connection = Depends(get_db)):
    return _pass_on(con, f"/documents/{doc_id}/pages/{page_no}/image", f"document-{doc_id}-page-{page_no}", True)


@router.get("/doc/{doc_id}/original")
def doc_original(doc_id: int, con: sqlite3.Connection = Depends(get_db)):
    return _pass_on(con, f"/documents/{doc_id}/original", f"document-{doc_id}")


@router.get("/doc/{doc_id}/archive")
def doc_archive(doc_id: int, con: sqlite3.Connection = Depends(get_db)):
    return _pass_on(con, f"/documents/{doc_id}/archive", f"document-{doc_id}-searchable")


# ---------------------------------------------------------------- settings: connecting

def view(con: sqlite3.Connection, fresh: bool = True) -> dict:
    """What the DocWiki part of Settings shows, asked of DocWiki now. Never holds the token."""
    cfg = connection.config()
    out = {"connected": cfg is not None, "url": cfg.url if cfg else "", "status": None, "problem": None,
           "sync": mirror.last_sync(con), "count": mirror.count(con), "trusted": "", "root_warning": "",
           "token_command": connection.TOKEN_COMMAND}
    try:
        out["trusted"] = fingerprint(connection.ca_path().read_text())
    except (OSError, IndexError, ValueError):
        pass
    if cfg:
        try:
            out["status"] = connection.status(con, max_age=0 if fresh else 60, deep=True)
            out["root_warning"] = connection.root_changed(out["status"])
        except Unavailable as exc:
            out["problem"] = exc.problem
    return out


def _page(request: Request, con: sqlite3.Connection, status: int = 200, **extra):
    ctx = {"dw": view(con), "pending": connection.get_state(con, "docwiki.pending"),
           "address": "", "error": None, "notice": ""}
    ctx.update(extra)
    return page_html(request, "settings_docwiki.html", status, **ctx)


@router.get("/settings/docwiki")
def settings_docwiki(request: Request, con: sqlite3.Connection = Depends(get_db)):
    return _page(request, con)


@router.post("/settings/docwiki/root")
def settings_root(request: Request, address: str = Form(""), con: sqlite3.Connection = Depends(get_db)):
    """Steps 1 and 2: the address, then DocWiki's root certificate, fetched and
    shown with its fingerprint. Nothing is trusted yet."""
    try:
        url = connection.normalise_address(address)
    except ValueError as exc:
        return _page(request, con, 400, address=address, error=str(exc), pending=None)
    try:
        pem = connection.fetch_root(url)
    except Unavailable as exc:
        return _page(request, con, 502, address=address, error=exc.problem, pending=None)
    connection.set_state(con, "docwiki.pending", {"url": url, "pem": pem, "fingerprint": fingerprint(pem),
                                                  "from": connection.root_url(url)})
    return RedirectResponse("/settings/docwiki#confirm", 303)


@router.post("/settings/docwiki/connect")
def settings_connect(request: Request, token: str = Form(""), confirmed: str = Form(""),
                     shown: str = Form(""), con: sqlite3.Connection = Depends(get_db)):
    """Steps 3 and 4: the owner has compared the fingerprint, gives the token,
    and DocWiki is asked for its status. Saved only if that works."""
    pending = connection.get_state(con, "docwiki.pending")
    if not pending:
        return RedirectResponse("/settings/docwiki", 303)
    if confirmed != "yes" or shown != pending["fingerprint"]:
        return _page(request, con, 400, error="Tick the box once you have compared the fingerprint with"
                     " DocWiki's console. The certificate is not trusted until you do.")
    try:
        connection.connect(con, pending["url"], pending["pem"], token)
    except Unavailable as exc:
        return _page(request, con, 400, error=exc.problem)
    mirror.sync(con)
    return RedirectResponse("/settings/docwiki?connected=1", 303)


@router.post("/settings/docwiki/cancel")
def settings_cancel(con: sqlite3.Connection = Depends(get_db)):
    connection._clear(con, "docwiki.pending")
    return RedirectResponse("/settings/docwiki", 303)


@router.post("/settings/docwiki/check")
def settings_check(request: Request, con: sqlite3.Connection = Depends(get_db)):
    """Asks DocWiki again now. Also lifts the stop put on after a rejected token."""
    connection._clear(con, "docwiki.blocked", "docwiki.status")
    dw = view(con, fresh=True)
    if dw["status"]:
        mirror.sync(con)
    return _page(request, con, dw=dw, notice="Checked just now.")


@router.post("/settings/docwiki/disconnect")
def settings_disconnect(con: sqlite3.Connection = Depends(get_db)):
    connection.disconnect(con)
    return RedirectResponse("/settings/docwiki", 303)
