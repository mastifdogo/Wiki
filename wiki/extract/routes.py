"""The import screens: upload, progress, review, accept."""
from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from ..config import get_settings
from ..db import get_db, now
from ..recipes import forms, store
from ..recipes.models import Recipe
from ..web import page_html
from . import imports

router = APIRouter()
OPEN = ("queued", "waiting", "reading", "ready", "failed")
BUSY = ("queued", "waiting", "reading")


def find(con: sqlite3.Connection, import_id: int) -> sqlite3.Row:
    imp = imports.get(con, import_id)
    if imp is None or imp["status"] == "discarded":
        raise HTTPException(404, "No such import.")
    return imp


def budget(con: sqlite3.Connection) -> dict:
    s = get_settings()
    return {"has_key": bool(s.anthropic_api_key), "key_from": s.key_from, "cap": s.spend_cap_usd,
            "spent": imports.spent_this_month(con), "model": s.recipe_model,
            "blocked": imports.blocked_reason(con, s)}


def open_count(con: sqlite3.Connection) -> int:
    return con.execute(
        f"SELECT COUNT(*) FROM recipe_imports WHERE status IN ({','.join('?' * len(OPEN))})",
        OPEN).fetchone()[0]


def checks(form: dict) -> list[str]:
    """What the owner should look at before accepting."""
    out: list[str] = []
    mark = lambda v: "[?]" in v
    for key, what in (("title", "The title"), ("description", "The description"),
                      ("yield_label", "What it makes"), ("notes", "The notes"),
                      ("source", "The source")):
        if mark(form[key]):
            out.append(f"{what} has a part that could not be read, marked [?].")
    for g in form["groups"]:
        if mark(g["name"]):
            out.append(f"A group name could not be read fully: “{g['name']}”.")
        for r in g["rows"]:
            name = r["item"].strip() or "an ingredient"
            if any(mark(r[k]) for k in ("qty", "unit", "item", "note")):
                out.append(f"“{name}” has a part that could not be read, marked [?].")
            elif r["item"].strip() and not r["qty"].strip():
                out.append(f"“{name}” has no amount. Fine if the recipe gives none.")
    for n, line in enumerate([s for s in form["steps"].split("\n") if s.strip()], 1):
        if mark(line):
            out.append(f"Step {n} has a part that could not be read, marked [?].")
    return out


def current_form(imp: sqlite3.Row) -> dict:
    if imp["draft_form"]:
        return json.loads(imp["draft_form"])
    if imp["result_json"]:
        return forms.from_recipe(Recipe.model_validate_json(imp["result_json"]))
    form = forms.blank()
    if imp["source_url"]:
        form["source"] = imp["source_url"]
    return form


def review_page(request: Request, con: sqlite3.Connection, imp: sqlite3.Row, form: dict,
                errors: list[str], status: int = 200, saved: bool = False):
    return page_html(
        request, "import_review.html", status, imp=imp, form=form, errors=errors,
        saved=saved, photos=imports.photos(con, imp["id"]),
        originals=imports.photos(con, imp["id"], "original"),
        by_claude=bool(imp["result_json"]), review=bool(imp["result_json"]),
        checks=checks(form) if imp["result_json"] else [], budget=budget(con))


# ---------------------------------------------------------------- upload

@router.get("/recipes/import")
def import_screen(request: Request, con: sqlite3.Connection = Depends(get_db)):
    return page_html(request, "import_new.html", budget=budget(con), errors=[], text="",
                     waiting=open_count(con), max_photos=imports.MAX_PHOTOS)


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


@router.post("/recipes/import/photos")
async def import_photos(request: Request, con: sqlite3.Connection = Depends(get_db)):
    """Photos (or a PDF) for one recipe, in order. The capture app posts here too
    and asks for JSON; client_key makes a repeated upload harmless."""
    posted = await request.form()
    files = []
    for f in posted.getlist("files"):
        if getattr(f, "filename", None) is None:
            continue
        data = await f.read(imports.MAX_UPLOAD + 1)
        if data:
            files.append((f.filename or "photo", data))
    key = str(posted.get("client_key") or "")[:100]
    try:
        import_id = imports.create_from_files(con, files, key or None)
    except imports.ImportError_ as e:
        if _wants_json(request):
            return JSONResponse({"error": str(e)}, 400)
        return page_html(request, "import_new.html", 400, budget=budget(con),
                         errors=[str(e)], text="", waiting=open_count(con),
                         max_photos=imports.MAX_PHOTOS)
    if _wants_json(request):
        imp = imports.get(con, import_id)
        return JSONResponse({"id": import_id, "status": imp["status"],
                             "url": f"/recipes/import/{import_id}"})
    return RedirectResponse(f"/recipes/import/{import_id}", 303)


@router.post("/recipes/import/text")
def import_text(request: Request, text: str = Form(""),
                con: sqlite3.Connection = Depends(get_db)):
    try:
        import_id = imports.create_from_text(con, text)
    except imports.ImportError_ as e:
        return page_html(request, "import_new.html", 400, budget=budget(con),
                         errors=[str(e)], text=text, waiting=open_count(con),
                         max_photos=imports.MAX_PHOTOS)
    return RedirectResponse(f"/recipes/import/{import_id}", 303)


# ---------------------------------------------------------------- progress and review

@router.get("/recipes/imports")
def import_list(request: Request, con: sqlite3.Connection = Depends(get_db)):
    rows = con.execute(
        f"SELECT * FROM recipe_imports WHERE status IN ({','.join('?' * len(OPEN))})"
        " ORDER BY id DESC", OPEN).fetchall()
    items = []
    for imp in rows:
        title = ""
        if imp["status"] in ("ready", "failed"):
            title = current_form(imp)["title"]
        first = imports.photos(con, imp["id"])[:1]
        items.append({"imp": imp, "title": title, "photo": first[0] if first else None,
                      "photos": len(imports.photos(con, imp["id"]))})
    return page_html(request, "import_list.html", items=items, budget=budget(con))


@router.get("/recipes/import/{import_id}")
def import_view(request: Request, import_id: int, con: sqlite3.Connection = Depends(get_db)):
    imp = find(con, import_id)
    if imp["status"] == "accepted":
        row = store.get_by_id(con, imp["recipe_id"]) if imp["recipe_id"] else None
        if row is None:
            raise HTTPException(404, "No such import.")
        return RedirectResponse(f"/r/{row['slug']}", 303)
    if imp["status"] in BUSY:
        return page_html(request, "import_progress.html", imp=imp,
                         photos=imports.photos(con, imp["id"]), budget=budget(con))
    return review_page(request, con, imp, current_form(imp), [])


@router.get("/recipes/import/{import_id}/status")
def import_status(request: Request, import_id: int, con: sqlite3.Connection = Depends(get_db)):
    """Polled by the progress page; also answers JSON for the capture app."""
    imp = find(con, import_id)
    if _wants_json(request):
        return JSONResponse({"id": imp["id"], "status": imp["status"],
                             "message": imp["wait_reason"] or imp["error"],
                             "url": f"/recipes/import/{imp['id']}"})
    if imp["status"] not in BUSY:
        return Response(status_code=204, headers={"HX-Redirect": f"/recipes/import/{imp['id']}"})
    return page_html(request, "_import_status.html", imp=imp)


@router.post("/recipes/import/{import_id}/save")
async def import_save(request: Request, import_id: int,
                      con: sqlite3.Connection = Depends(get_db)):
    imp = find(con, import_id)
    if imp["status"] not in ("ready", "failed"):
        raise HTTPException(409, "This import cannot be changed now.")
    posted = await request.form()
    form = forms.from_post(posted)
    con.execute("UPDATE recipe_imports SET draft_form = ?, updated_at = ? WHERE id = ?",
                (json.dumps(form), now(), imp["id"]))
    con.commit()
    imp = find(con, import_id)
    if posted.get("action") != "accept":
        return review_page(request, con, imp, form, [], saved=True)
    recipe, errors = forms.to_recipe(form)
    if recipe:
        try:
            comment = ("Read by Claude from the original, then checked and accepted"
                       if imp["result_json"] else "Typed in by hand from the original")
            row = store.save(con, recipe_id=None, recipe=recipe, comment=comment)
        except store.PageError as e:
            errors = [str(e)]
        else:
            t = now()
            con.execute("UPDATE recipes SET import_id = ? WHERE id = ?", (imp["id"], row["id"]))
            con.execute("UPDATE recipe_imports SET status = 'accepted', recipe_id = ?,"
                        " updated_at = ? WHERE id = ?", (row["id"], t, imp["id"]))
            con.commit()
            return RedirectResponse(f"/r/{row['slug']}", 303)
    return review_page(request, con, imp, form, errors, 400)


@router.post("/recipes/import/{import_id}/retry")
def import_retry(import_id: int, con: sqlite3.Connection = Depends(get_db)):
    imp = find(con, import_id)
    if imp["status"] != "failed":
        raise HTTPException(409, "Only a failed import can be tried again.")
    imports.retry(con, imp["id"])
    return RedirectResponse(f"/recipes/import/{imp['id']}", 303)


@router.post("/recipes/import/{import_id}/discard")
def import_discard(import_id: int, con: sqlite3.Connection = Depends(get_db)):
    imp = find(con, import_id)
    if imp["status"] == "accepted":
        raise HTTPException(409, "This import is already a recipe. Delete the recipe instead.")
    imports.delete_import(con, imp["id"])
    return RedirectResponse("/recipes/imports", 303)


@router.get("/media/recipe-photos/{photo_id}")
def recipe_photo(photo_id: int, con: sqlite3.Connection = Depends(get_db)):
    row = con.execute("SELECT * FROM recipe_photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None or not imports.photo_path(row).is_file():
        raise HTTPException(404, "No such photo.")
    headers = {"X-Content-Type-Options": "nosniff"}
    if row["kind"] == "original":
        headers["Content-Disposition"] = 'attachment; filename="original.pdf"'
    return FileResponse(imports.photo_path(row), media_type=row["media_type"], headers=headers)
