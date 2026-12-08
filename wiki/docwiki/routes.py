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


# ---------------------------------------------------------------- ask

def _claude_state(con: sqlite3.Connection) -> str:
    """DocWiki's own word on whether its Claude is available (a free status call)."""
    try:
        return str((connection.status(con).get("claude") or {}).get("state") or "")
    except Unavailable:
        return ""


def _ask_page(request: Request, con: sqlite3.Connection, status: int = 200, **ctx):
    from . import ask
    base = {"asked": None, "question": "", "problem": None, "saved": None, "matches": None, "answer_html": "",
            "history": ask.history(con), "connected": connection.config() is not None,
            "claude": _claude_state(con) if connection.config() else ""}
    base.update(ctx)
    return page_html(request, "ask.html", status, **base)


def _show_question(request: Request, con: sqlite3.Connection, q: dict, **ctx):
    from .. import links
    from . import ask
    return _ask_page(request, con, asked=q, question=q["question"],
                     answer_html=links.render(con, q["answer"]) if q["answer"] else "",
                     matches=ask.local_matches(con, q["question"]), **ctx)


@router.get("/ask")
def ask_form(request: Request, con: sqlite3.Connection = Depends(get_db)):
    return _ask_page(request, con)          # opening the page asks nothing


@router.post("/ask")
def ask_send(request: Request, question: str = Form(""), again: str = Form(""),
             con: sqlite3.Connection = Depends(get_db)):
    """The only place a question is sent, and only because the button was pressed."""
    from . import ask
    question = " ".join(question.split())
    if len(question) < 3:
        return _ask_page(request, con, 400, question=question,
                         problem=connection.Problem("other", "Type a question first", ""))
    saved = ask.saved_answer(con, question)
    if saved and again != "yes":            # already paid for: show it, do not ask again
        return RedirectResponse(f"/ask/{saved['id']}?saved=1", 303)
    try:
        q = ask.ask(con, question)
    except Unavailable as exc:
        return _ask_page(request, con, 502, question=question, problem=exc.problem,
                         matches=ask.local_matches(con, question))
    return RedirectResponse(f"/ask/{q['id']}", 303)


@router.get("/ask/{question_id}")
def ask_view(request: Request, question_id: int, saved: str = "", con: sqlite3.Connection = Depends(get_db)):
    from . import ask
    q = ask.get(con, question_id)
    if q is None:
        return RedirectResponse("/ask", 303)
    return _show_question(request, con, q, saved=bool(saved))


@router.post("/ask/{question_id}/page")
def ask_to_page(request: Request, question_id: int, con: sqlite3.Connection = Depends(get_db)):
    """Opens the page editor filled in with the question and answer. Nothing
    is a page until the person saves it there."""
    from .. import pages
    from . import ask
    q = ask.get(con, question_id)
    if q is None:
        return RedirectResponse("/ask", 303)
    title, body = ask.page_text(q)
    return page_html(request, "page_edit.html", page=None, title=title, body=body, tags="", comment="",
                     base_rev=0, error="", preview=pages.render(con, body), files=[],
                     notice="This is the answer as a new page. Check it against the documents, change what"
                            " you like, then save.")


# ---------------------------------------------------------------- draft pages from summaries

def _drafts_page(request: Request, con: sqlite3.Connection, status: int = 200, **ctx):
    from . import drafts
    tags = [name for name, _ in mirror.tags(con) if name != "local_only"]
    base = {"waiting": drafts.waiting(con), "tags": tags, "problem": None, "kind": "tag", "value": "",
            "connected": connection.config() is not None,
            "claude": _claude_state(con) if connection.config() else ""}
    base.update(ctx)
    return page_html(request, "drafts.html", status, **base)


@router.get("/drafts")
def drafts_list(request: Request, kind: str = "tag", value: str = "", con: sqlite3.Connection = Depends(get_db)):
    return _drafts_page(request, con, kind=kind if kind in ("tag", "correspondent") else "tag", value=value)


@router.post("/drafts")
def drafts_request(request: Request, kind: str = Form("tag"), value: str = Form(""),
                   con: sqlite3.Connection = Depends(get_db)):
    """The only place a summary is asked for, and only because the button was pressed."""
    from . import drafts
    try:
        d = drafts.request(con, kind, value)
    except Unavailable as exc:
        return _drafts_page(request, con, 503 if exc.problem.http == 503 else 400, problem=exc.problem,
                            kind=kind, value=value)
    return RedirectResponse(f"/drafts/{d['id']}", 303)


def _draft_view(request: Request, con: sqlite3.Connection, d: dict, status: int = 200, error: str = "",
                saved: bool = False, tags: str = ""):
    from .. import links
    return page_html(request, "draft_view.html", status, d=d, error=error, saved=saved, tags=tags,
                     preview=links.render(con, d["markdown"]))


@router.get("/drafts/{draft_id}")
def draft_view(request: Request, draft_id: int, con: sqlite3.Connection = Depends(get_db)):
    from . import drafts
    d = drafts.get(con, draft_id)
    if d is None or d["status"] == "discarded":
        return RedirectResponse("/drafts", 303)
    if d["status"] == "accepted" and d["page_id"]:
        from .. import pages
        page = pages.get_by_id(con, d["page_id"])
        if page:
            return RedirectResponse(f"/p/{page['slug']}", 303)
    return _draft_view(request, con, d)


@router.post("/drafts/{draft_id}")
def draft_save(request: Request, draft_id: int, title: str = Form(""), body: str = Form(""),
               tags: str = Form(""), action: str = Form("keep"), con: sqlite3.Connection = Depends(get_db)):
    from .. import pages
    from . import drafts
    d = drafts.get(con, draft_id)
    if d is None or d["status"] != "unchecked":
        return RedirectResponse("/drafts", 303)
    if action == "discard":
        drafts.discard(con, draft_id)
        return RedirectResponse("/drafts", 303)
    drafts.keep_edit(con, draft_id, title, body)
    d = drafts.get(con, draft_id)
    if action != "accept":
        return _draft_view(request, con, d, saved=True, tags=tags)
    try:
        page = drafts.accept(con, d, pages.parse_tags(tags))
    except pages.PageError as e:
        return _draft_view(request, con, d, 400, error=str(e), tags=tags)
    return RedirectResponse(f"/p/{page['slug']}", 303)
