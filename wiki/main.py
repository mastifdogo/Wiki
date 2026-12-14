"""The web application."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse)
from fastapi.staticfiles import StaticFiles

from . import attachments, auth, fetch, jobs, links, pages, updates, webimport
from .config import get_settings
from .db import connect, get_db
from .markdown import slugify
from .recipes import store as recipe_store
from .docwiki.routes import router as docwiki_router
from .extract.routes import router as import_router
from .recipes.routes import router as recipes_router
from .backup_routes import router as backup_router
from .web import HERE, page_html


OPEN_PATHS = ("/login", "/setup", "/static/", "/healthz")
CSP = ("default-src 'self'; img-src 'self' data: blob:; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def create_app() -> FastAPI:
    app = FastAPI(title="Wiki", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.throttle = auth.LoginThrottle()
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    @app.middleware("http")
    async def gate(request: Request, call_next):
        path = request.url.path
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if not auth.same_origin(request.headers, request.headers.get("host", "")):
                return PlainTextResponse("Request did not come from this site.", 403)
        if not path.startswith(OPEN_PATHS):
            con = connect()
            try:
                ok = auth.session_valid(con, request.cookies.get(auth.COOKIE))
                change = ok and auth.must_change(con)
                fresh = not ok and not auth.has_password(con)
            finally:
                con.close()
            if fresh:       # no password yet: the page says how to get the generated one
                return RedirectResponse("/setup", 303)
            if not ok:
                accept = request.headers.get("accept", "")
                script = "application/json" in accept and "text/html" not in accept
                if request.method == "GET" and "hx-request" not in request.headers and not script:
                    nxt = path + ("?" + request.url.query if request.url.query else "")
                    return RedirectResponse("/login?next=" + quote(nxt), 303)
                return PlainTextResponse("Log in first.", 401)
            if change and path not in ("/account/password", "/logout"):
                return RedirectResponse("/account/password", 303)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if not path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        elif "Cache-Control" not in response.headers:
            # Ask each time whether it changed (an ETag answer is tiny), so the
            # pages after an update never run with the stylesheet from before it.
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.include_router(router)
    app.include_router(import_router)
    app.include_router(docwiki_router)
    app.include_router(recipes_router)
    app.include_router(backup_router)
    return app


from fastapi import APIRouter  # noqa: E402

router = APIRouter()


@router.get("/capture")
def capture(request: Request):
    """The phone app: photograph a recipe, send it, watch it being read."""
    from .extract import imports
    return page_html(request, "capture.html", max_photos=imports.MAX_PHOTOS)


@router.get("/capture/recipes.json")
def capture_recipes(request: Request, have: str = "", con: sqlite3.Connection = Depends(get_db)):
    """Every published recipe, drawn, for the phone to keep and read with no
    network. `have` is the stamp of the copy the phone holds already."""
    import hashlib
    from .recipes.routes import view_model
    from .web import templates
    rows = recipe_store.all_published(con)
    stamp = hashlib.sha256(repr([(r["id"], r["slug"], r["rev_no"], r["updated_at"]) for r in rows]
                                + [updates.installed_version()]).encode()).hexdigest()[:20]
    if have == stamp:
        return JSONResponse({"stamp": stamp, "unchanged": True})
    out = []
    for row in rows:
        recipe = recipe_store.load(row)
        vm = view_model(con, recipe)
        html = templates.get_template("_recipe_body.html").render(recipe=recipe, vm=vm)
        words = " ".join([recipe.title, " ".join(recipe.tags)]
                         + [i.item for g in recipe.groups for i in g.ingredients])
        out.append({"id": row["id"], "slug": row["slug"], "title": recipe.title, "tags": recipe.tags,
                    "unmarked": bool(vm["unmarked"]), "words": words.lower(), "html": html})
    return JSONResponse({"stamp": stamp, "recipes": out})


@router.get("/capture/update.json")
def capture_update():
    """What the phone app shows about the wiki's version and its updater."""
    up = updates.view()
    return JSONResponse({"available": up["available"], "installed": up["installed"],
                         "pending": up["pending"], "checked": up["checked"],
                         "state": up["status"].get("state", ""), "message": up["status"].get("message", "")})


@router.get("/capture/sw.js")
def capture_worker():
    """The capture app's service worker. It lives with the other static files
    but is served from here so that it may look after /capture itself."""
    return FileResponse(HERE / "static" / "capture" / "sw.js", media_type="text/javascript",
                        headers={"Service-Worker-Allowed": "/capture", "Cache-Control": "no-cache"})


def safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return "/"


# ---------------------------------------------------------------- login

@router.get("/healthz")
def healthz():
    return PlainTextResponse("ok")


def _signed_in(con: sqlite3.Connection, request: Request, trusted: bool, target: str):
    token, max_age = auth.create_session(con, trusted, request.headers.get("user-agent", ""))
    response = RedirectResponse(target, 303)
    response.set_cookie(
        auth.COOKIE, token, httponly=True, samesite="lax", path="/",
        secure=not get_settings().dev, max_age=max_age if trusted else None)
    return response


@router.get("/setup")
def setup_form(request: Request, con: sqlite3.Connection = Depends(get_db)):
    """No password yet. First boot makes one (pitfall 15): until it has, the
    page says how to get one. Nobody can choose it from here, or whoever
    reached the wiki first could take it."""
    if auth.has_password(con):
        return RedirectResponse("/login", 303)
    return page_html(request, "setup.html")


@router.get("/login")
def login_form(request: Request, next: str = "/",
               con: sqlite3.Connection = Depends(get_db)):
    if not auth.has_password(con):
        return RedirectResponse("/setup", 303)
    return page_html(request, "login.html", next=safe_next(next), error="")


@router.post("/login")
def login(request: Request, password: str = Form(""), trusted: str = Form(""),
          next: str = Form("/"), con: sqlite3.Connection = Depends(get_db)):
    throttle: auth.LoginThrottle = request.app.state.throttle
    if throttle.blocked():
        return page_html(request, "login.html", 429, next=safe_next(next),
                         error="Too many wrong passwords. Wait five minutes and try again.")
    row = con.execute("SELECT password_hash FROM auth WHERE id = 1").fetchone()
    if not row or not auth.verify_password(password, row["password_hash"]):
        throttle.fail()
        return page_html(request, "login.html", 401, next=safe_next(next),
                         error="Wrong password.")
    throttle.reset()
    return _signed_in(con, request, trusted == "1", safe_next(next))


@router.post("/logout")
def logout(request: Request, con: sqlite3.Connection = Depends(get_db)):
    auth.end_session(con, request.cookies.get(auth.COOKIE))
    response = RedirectResponse("/login", 303)
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@router.get("/account/password")
def password_form(request: Request, con: sqlite3.Connection = Depends(get_db)):
    """The first sign-in's page (no sidebar). Later, changing the password is
    Settings' Account tab."""
    if not auth.must_change(con):
        return RedirectResponse("/settings/account", 303)
    return page_html(request, "password.html", forced=True, error="")


@router.post("/account/password")
def password_change(request: Request, current: str = Form(""), new: str = Form(""),
                    again: str = Form(""), con: sqlite3.Connection = Depends(get_db)):
    forced = auth.must_change(con)
    row = con.execute("SELECT password_hash FROM auth WHERE id = 1").fetchone()
    error = ""
    if not auth.verify_password(current, row["password_hash"]):
        error = "The current password is wrong."
    elif len(new) < auth.MIN_PASSWORD:
        error = f"Choose a password of at least {auth.MIN_PASSWORD} characters."
    elif new != again:
        error = "The two new passwords are not the same."
    elif new == current:
        error = "The new password must differ from the current one."
    if error:
        return page_html(request, "password.html", 400, forced=forced, error=error)
    auth.set_password(con, new, must_change=False)
    auth.end_other_sessions(con, request.cookies.get(auth.COOKIE))
    return RedirectResponse("/", 303)


# ---------------------------------------------------------------- settings, updates

# Settings is one window with a row of tabs, each its own page; Updates is
# one of them. /settings opens the first.

@router.get("/settings")
def settings_page():
    return RedirectResponse("/settings/account", 303)


@router.get("/settings/account")
def settings_account(request: Request):
    return page_html(request, "password.html", forced=False, error="")


@router.get("/settings/appearance")
def settings_appearance(request: Request):
    return page_html(request, "settings.html", tab="appearance")


@router.get("/settings/claude")
def settings_claude_page(request: Request, con: sqlite3.Connection = Depends(get_db)):
    from .extract.routes import budget
    return page_html(request, "settings.html", tab="claude", budget=budget(con),
                     said=_CLAUDE_SAID.get(request.query_params.get("said", ""), ""), claude_error="")


@router.get("/settings/wiki")
def settings_wiki(request: Request, con: sqlite3.Connection = Depends(get_db)):
    from . import status
    from .docwiki.routes import view as docwiki_view
    return page_html(request, "settings.html", tab="wiki", st=status.report(con), dw=docwiki_view(con))


_CLAUDE_SAID = {
    "ok": "The API key is saved, and the Claude API accepts it. Imports that were waiting are being read.",
    "unknown": "The API key is saved. The Claude API could not be reached to check it just now.",
    "removed": "The saved API key is forgotten.",
    "cap": "The monthly cap is saved.",
}


@router.post("/settings/claude")
def settings_claude(request: Request, action: str = Form(""), api_key: str = Form(""),
                    cap: str = Form(""), con: sqlite3.Connection = Depends(get_db)):
    """The API key and the monthly cap. The key is written to the wiki's own
    folder and is never sent back to a browser, logged or put in a backup."""
    from . import config
    from .extract import claude, imports
    from .extract.routes import budget

    def again(message: str):
        return page_html(request, "settings.html", status=422, tab="claude", budget=budget(con),
                         said="", claude_error=message)

    def wake_waiting() -> None:
        for row in con.execute("SELECT id FROM recipe_imports WHERE status = 'waiting'").fetchall():
            jobs.wake(con, imports.JOB, row["id"])

    try:
        if action == "key":
            key = config.check_api_key(api_key)
            state = claude.key_state(key)
            if state == "rejected":
                return again("The Claude API does not accept that key, so it was not saved. Copy it"
                             " again from the Anthropic console; it is shown there only once.")
            config.save_claude(api_key=key)
            wake_waiting()
            said = state
        elif action == "remove":
            config.save_claude(api_key="")
            said = "removed"
        elif action == "cap":
            config.save_claude(cap=config.check_cap(cap))
            wake_waiting()
            said = "cap"
        else:
            return again("Nothing was changed.")
    except ValueError as e:
        return again(str(e))
    except OSError:
        return again(f"The wiki cannot write to {config.keys_dir()}. Inside the container, as root:"
                     f" install -d -m 0700 -o wiki -g wiki {config.keys_dir()}")
    return RedirectResponse(f"/settings/claude?said={said}", 303)


@router.get("/settings/updates")
def updates_page(request: Request, asked: str = "", token: str = ""):
    up = updates.view()
    return page_html(request, "updates.html", up=up, asked=bool(asked) or up["pending"], token_bad=token == "bad")


@router.get("/updates")
def updates_moved():
    """Bookmarks from before Updates became a Settings tab."""
    return RedirectResponse("/settings/updates", 303)


# /updates/check and /updates/auto stay too: the phone app posts to the first.
@router.post("/settings/updates/check")
@router.post("/updates/check")
def updates_check(request: Request):
    if updates.available():
        updates.ask_for_check()
    if "application/json" in request.headers.get("accept", ""):     # the phone app
        return JSONResponse({"asked": updates.available()})
    return RedirectResponse("/settings/updates?asked=1", 303)


@router.post("/settings/updates/token")
def updates_token(token: str = Form(""), clear: str = Form("")):
    if updates.available():
        try:
            updates.save_token("clear" if clear else token)
        except ValueError:
            return RedirectResponse("/settings/updates?token=bad", 303)
        return RedirectResponse("/settings/updates?asked=1", 303)
    return RedirectResponse("/settings/updates", 303)


@router.post("/settings/updates/auto")
@router.post("/updates/auto")
def updates_auto(auto: str = Form("")):
    if updates.available():
        updates.set_auto(auto == "on")
    return RedirectResponse("/settings/updates", 303)


# ---------------------------------------------------------------- pages

def find_page(con: sqlite3.Connection, slug: str) -> sqlite3.Row:
    page = pages.get(con, slug)
    if page is None:
        raise HTTPException(404, "No such page.")
    return page


@router.get("/")
def home(con: sqlite3.Connection = Depends(get_db)):
    return RedirectResponse("/p/home" if pages.get(con, "home") else "/pages", 303)


def _page_origin(con: sqlite3.Connection, page_id: int):
    from .docwiki import drafts
    return drafts.for_page(con, page_id)


@router.get("/p/{slug}")
def page_view(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    page = pages.get(con, slug)
    if page is None:
        target = pages.redirect_target(con, slug)
        if target:
            return RedirectResponse(f"/p/{target['slug']}?from={quote(slug)}", 303)
        return page_html(request, "page_missing.html", 404, slug=slug,
                         title=slug.replace("-", " ").capitalize())
    came_from = request.query_params.get("from", "")
    return page_html(
        request, "page_view.html", page=page, html=pages.render(con, page["body"]),
        origin=_page_origin(con, page["id"]),
        tags=pages.tags_of(con, page["id"]), backlinks=pages.backlinks(con, page),
        came_from=came_from if pages.redirect_target(con, came_from) else "")


@router.get("/new")
def page_new(request: Request, title: str = "", con: sqlite3.Connection = Depends(get_db)):
    existing = pages.get(con, slugify(title)) if title else None
    if existing:
        return RedirectResponse(f"/p/{existing['slug']}/edit", 303)
    return page_html(request, "page_edit.html", page=None, title=title, body="",
                     tags="", comment="", base_rev=0, error="", preview="", files=[])


@router.post("/new/from-url")
def page_from_url(request: Request, url: str = Form(""),
                  con: sqlite3.Connection = Depends(get_db)):
    """Read a web page into the editor. Nothing is saved until Save is pressed."""
    title = body = error = notice = ""
    try:
        html, final = fetch.fetch_html(url)
        title, body = webimport.page_from_html(html, final)
        notice = (f"Read from {final}. Nothing is saved yet: check the text, then press Save."
                  " Pictures are not brought along.")
    except fetch.FetchError as e:
        error = str(e)
    return page_html(request, "page_edit.html", page=None, title=title, body=body,
                     tags="", comment="", base_rev=0, error=error, notice=notice,
                     preview=pages.render(con, body), files=[], url=url if error else "")


@router.get("/p/{slug}/edit")
def page_edit(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    return page_html(
        request, "page_edit.html", page=page, title=page["title"], body=page["body"],
        tags=", ".join(pages.tags_of(con, page["id"])), comment="",
        base_rev=page["rev_no"], error="", preview=pages.render(con, page["body"]),
        files=attachments.for_page(con, page["id"]))


@router.post("/save")
def page_save(request: Request, page_id: str = Form(""), title: str = Form(""),
              body: str = Form(""), tags: str = Form(""), comment: str = Form(""),
              base_rev: int = Form(0), con: sqlite3.Connection = Depends(get_db)):
    pid = int(page_id) if page_id.isdigit() else None
    try:
        page = pages.save(con, page_id=pid, title=title, body=body,
                          tags=pages.parse_tags(tags), comment=comment,
                          base_rev=base_rev if pid else None)
    except pages.PageError as e:
        current = pages.get_by_id(con, pid) if pid else None
        conflict = isinstance(e, pages.Conflict)
        error = str(e)
        if conflict:
            error += (" Your text is still in the box below. Saving again will replace"
                      " the other version; it stays in the history.")
        return page_html(
            request, "page_edit.html", 409 if conflict else 400,
            page=current, title=title, body=body, tags=tags, comment=comment,
            base_rev=current["rev_no"] if (conflict and current) else base_rev,
            error=error, preview=pages.render(con, body),
            files=attachments.for_page(con, pid) if current else [])
    return RedirectResponse(f"/p/{page['slug']}", 303)


@router.post("/preview")
def preview(body: str = Form(""), con: sqlite3.Connection = Depends(get_db)):
    return HTMLResponse(pages.render(con, body))


@router.get("/p/{slug}/history")
def page_history(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    return page_html(request, "page_history.html", page=page,
                     revisions=pages.revisions(con, page["id"]))


@router.get("/p/{slug}/rev/{rev_no}")
def page_revision(request: Request, slug: str, rev_no: int,
                  con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    rev = pages.revision(con, page["id"], rev_no)
    if rev is None:
        raise HTTPException(404, "No such revision.")
    return page_html(request, "page_revision.html", page=page, rev=rev,
                     html=pages.render(con, rev["body"]))


@router.get("/p/{slug}/diff")
def page_diff(request: Request, slug: str, a: int, b: int,
              con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    ra, rb = pages.revision(con, page["id"], a), pages.revision(con, page["id"], b)
    if ra is None or rb is None:
        raise HTTPException(404, "No such revision.")
    return page_html(request, "page_diff.html", page=page, a=ra, b=rb,
                     rows=pages.diff_rows(ra, rb))


@router.post("/p/{slug}/restore/{rev_no}")
def page_restore(slug: str, rev_no: int, con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    try:
        pages.restore(con, page, rev_no)
    except pages.PageError as e:
        raise HTTPException(404, str(e))
    return RedirectResponse(f"/p/{page['slug']}", 303)


@router.get("/p/{slug}/delete")
def page_delete_confirm(request: Request, slug: str,
                        con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    return page_html(
        request, "page_delete.html", page=page,
        revisions=len(pages.revisions(con, page["id"])),
        files=len(attachments.for_page(con, page["id"])),
        backlinks=pages.backlinks(con, page))


@router.post("/p/{slug}/delete")
def page_delete(slug: str, con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    for stored in pages.delete(con, page):
        (get_settings().attachments_dir / stored).unlink(missing_ok=True)
    return RedirectResponse("/pages", 303)


# ---------------------------------------------------------------- attachments

@router.post("/p/{slug}/attachments")
async def attachment_add(request: Request, slug: str, file: UploadFile = File(...),
                         con: sqlite3.Connection = Depends(get_db)):
    page = find_page(con, slug)
    error = ""
    data = await file.read(attachments.MAX_BYTES + 1)
    try:
        attachments.add(con, page["id"], file.filename or "image", data)
    except attachments.AttachmentError as e:
        error = str(e)
    # Always 200: htmx does not show the body of an error answer.
    return page_html(request, "_attachments.html", page=page,
                     files=attachments.for_page(con, page["id"]), file_error=error)


@router.post("/p/{slug}/attachments/fetch")
def attachment_fetch(request: Request, slug: str, url: str = Form(""),
                     con: sqlite3.Connection = Depends(get_db)):
    """Download an image from the web once and keep it as an attachment."""
    page = find_page(con, slug)
    error = ""
    url = url.strip()
    try:
        data, name = fetch.fetch_image(url, attachments.MAX_BYTES)
        attachments.add(con, page["id"], name, data, source_url=url)
    except (fetch.FetchError, attachments.AttachmentError) as e:
        error = str(e)
    return page_html(request, "_attachments.html", page=page,
                     files=attachments.for_page(con, page["id"]), file_error=error)


@router.post("/attachments/{att_id}/delete")
def attachment_delete(request: Request, att_id: int,
                      con: sqlite3.Connection = Depends(get_db)):
    att = attachments.get(con, att_id)
    if att is None:
        raise HTTPException(404, "No such attachment.")
    page = pages.get_by_id(con, att["page_id"])
    attachments.delete(con, att)
    return page_html(request, "_attachments.html", page=page,
                     files=attachments.for_page(con, page["id"]), file_error="")


@router.get("/media/attachments/{att_id}/{filename}")
def attachment_file(att_id: int, filename: str, con: sqlite3.Connection = Depends(get_db)):
    att = attachments.get(con, att_id)
    if att is None or not attachments.path_of(att).is_file():
        raise HTTPException(404, "No such attachment.")
    return FileResponse(attachments.path_of(att), media_type=att["media_type"],
                        headers={"Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------------- lists and search

@router.get("/pages")
def page_list(request: Request, con: sqlite3.Connection = Depends(get_db)):
    rows = con.execute(
        "SELECT slug, title, updated_at FROM pages ORDER BY title COLLATE NOCASE").fetchall()
    recent = con.execute(
        "SELECT slug, title, updated_at FROM pages ORDER BY updated_at DESC, id DESC LIMIT 10"
    ).fetchall()
    return page_html(request, "page_list.html", pages=rows, recent=recent)


@router.get("/wanted")
def wanted(request: Request, con: sqlite3.Connection = Depends(get_db)):
    return page_html(request, "wanted.html", wanted=links.wanted(con))


@router.get("/tags")
def tag_list(request: Request, con: sqlite3.Connection = Depends(get_db)):
    rows = con.execute(
        "SELECT tag, COUNT(*) AS n FROM page_tags GROUP BY tag ORDER BY tag").fetchall()
    return page_html(request, "tags.html", tags=rows)


@router.get("/tag/{tag}")
def tag_view(request: Request, tag: str, con: sqlite3.Connection = Depends(get_db)):
    rows = con.execute(
        "SELECT p.slug, p.title, p.updated_at FROM page_tags t JOIN pages p ON p.id = t.page_id"
        " WHERE t.tag = ? ORDER BY p.title COLLATE NOCASE", (tag,)).fetchall()
    return page_html(request, "tag.html", tag=tag, pages=rows)


@router.get("/search")
def search(request: Request, q: str = "", con: sqlite3.Connection = Depends(get_db)):
    from .docwiki import connection as dw_connection, documents as dw_documents
    has_q = bool(q.strip())
    docs, doc_problem, titles_only = dw_documents.search(con, q) if has_q else ([], None, False)
    return page_html(request, "search.html", q=q,
                     page_results=pages.search(con, q) if has_q else [],
                     recipe_results=recipe_store.search(con, q) if has_q else [],
                     doc_results=docs, doc_problem=doc_problem, doc_titles_only=titles_only,
                     docwiki_connected=dw_connection.config() is not None)


app = create_app()
