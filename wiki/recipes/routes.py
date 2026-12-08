"""Recipe pages."""
from __future__ import annotations

import io
import sqlite3
import zipfile
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .. import fetch, links, webimport
from ..config import get_settings
from ..db import get_db
from ..extract import imports
from ..markdown import slugify
from ..web import page_html
from . import export, forms, store
from .models import (Recipe, StepAmount, format_frac, format_quantity,
                     has_unmarked_amounts, split_step)

router = APIRouter()


def find(con: sqlite3.Connection, slug: str) -> sqlite3.Row:
    row = store.get(con, slug)
    if row is None:
        raise HTTPException(404, "No such recipe.")
    return row


def view_model(con: sqlite3.Connection, recipe: Recipe) -> dict:
    """The recipe as the templates draw it, at its original size."""
    groups = []
    for g in recipe.groups:
        groups.append({"name": g.name, "ingredients": [{
            "q": i.quantity.model_dump() if i.quantity else None,
            "amount": (format_quantity(i.quantity) + " " + i.unit).strip(),
            "unit": i.unit, "item": i.item, "note": i.note, "scales": i.scales,
        } for i in g.ingredients]})
    steps = []
    for step in recipe.steps:
        pieces = []
        for p in split_step(step, recipe):
            if isinstance(p, StepAmount):
                pieces.append({"q": p.quantity.model_dump(), "unit": p.unit, "scales": p.scales,
                               "amount": (format_quantity(p.quantity) + " " + p.unit).strip()})
            else:
                pieces.append({"text": p})
        steps.append(pieces)
    total = None
    if recipe.prep_minutes is not None and recipe.cook_minutes is not None:
        total = export.minutes(recipe.prep_minutes + recipe.cook_minutes)
    return {
        "groups": groups, "steps": steps,
        "yield_q": recipe.yield_amount.model_dump() if recipe.yield_amount else None,
        "yield_text": format_frac(recipe.yield_amount) if recipe.yield_amount else "",
        "prep": export.minutes(recipe.prep_minutes), "cook": export.minutes(recipe.cook_minutes),
        "total": total,
        "description_html": links.render(con, recipe.description) if recipe.description else "",
        "notes_html": links.render(con, recipe.notes) if recipe.notes else "",
        "unmarked": has_unmarked_amounts(recipe),
    }


@router.get("/recipes")
def recipe_list(request: Request, tag: str = "", con: sqlite3.Connection = Depends(get_db)):
    if tag:
        rows = con.execute(
            "SELECT r.* FROM recipe_tags t JOIN recipes r ON r.id = t.recipe_id"
            " WHERE t.tag = ? AND r.status = 'published' ORDER BY r.title COLLATE NOCASE",
            (tag,)).fetchall()
    else:
        rows = store.all_published(con)
    tags = con.execute(
        "SELECT t.tag, COUNT(*) AS n FROM recipe_tags t JOIN recipes r ON r.id = t.recipe_id"
        " WHERE r.status = 'published' GROUP BY t.tag ORDER BY t.tag").fetchall()
    recipes = []
    for row in rows:
        r = store.load(row)
        recipes.append({"slug": row["slug"], "title": row["title"],
                        "description": r.description.split("\n")[0][:160],
                        "makes": (f"{format_frac(r.yield_amount)} " if r.yield_amount else "")
                        + r.yield_label})
    open_imports = con.execute(
        "SELECT COUNT(*) FROM recipe_imports WHERE status IN"
        " ('queued', 'waiting', 'reading', 'ready', 'failed')").fetchone()[0]
    return page_html(request, "recipe_list.html", recipes=recipes, tags=tags, tag=tag,
                     open_imports=open_imports)


@router.get("/recipes/new")
def recipe_new(request: Request, title: str = "", con: sqlite3.Connection = Depends(get_db)):
    existing = store.get(con, slugify(title)) if title else None
    if existing:
        return RedirectResponse(f"/r/{existing['slug']}/edit", 303)
    return page_html(request, "recipe_edit.html", row=None, form=forms.blank(title),
                     base_rev=0, errors=[])


@router.post("/recipes/from-url")
def recipe_from_url(request: Request, url: str = Form(""),
                    con: sqlite3.Connection = Depends(get_db)):
    """Read a recipe from a web page into the form. Nothing is saved until Save.
    A page with no recipe data goes to Claude as text and comes back as a draft."""
    form, errors, notice = forms.blank(), [], ""
    try:
        html, final = fetch.fetch_html(url)
        node = webimport.find_recipe(html)
        if node is None:
            blocked = imports.blocked_reason(con, get_settings())
            if blocked:
                errors = ["That page does not publish its recipe in a form the wiki can read"
                          " by itself, and it cannot be sent to Claude right now. "
                          + blocked.replace("so this import is waiting", "so imports wait")
                          + " Nothing was imported."]
            else:
                _title, text = webimport.page_from_html(html, final)
                import_id = imports.create_from_text(con, text[:imports.MAX_TEXT], url=final)
                return RedirectResponse(f"/recipes/import/{import_id}", 303)
        else:
            form = webimport.recipe_form(node, final)
            notice = (f"Read from {final}, from the recipe data the page publishes; nothing"
                      " was sent to Claude. Nothing is saved yet: check every amount against"
                      " the original, then press Save.")
    except (fetch.FetchError, imports.ImportError_) as e:
        errors = [str(e)]
    return page_html(request, "recipe_edit.html", row=None, form=form, base_rev=0,
                     errors=errors, notice=notice, url=url if errors else "")


@router.get("/recipes/export.zip")
def recipe_export_all(con: sqlite3.Connection = Depends(get_db)):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for row in store.all_published(con):
            z.writestr(f"recipes/{row['slug']}.md", export.to_markdown(store.load(row)))
    return Response(buf.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="recipes.zip"'})


@router.post("/recipes/save")
async def recipe_save(request: Request, con: sqlite3.Connection = Depends(get_db)):
    posted = await request.form()
    form = forms.from_post(posted)
    rid = str(posted.get("recipe_id") or "")
    recipe_id = int(rid) if rid.isdigit() else None
    base = str(posted.get("base_rev") or "0")
    base_rev = int(base) if base.isdigit() else 0
    current = store.get_by_id(con, recipe_id) if recipe_id else None
    recipe, errors = forms.to_recipe(form)
    status = 200
    if recipe:
        try:
            row = store.save(con, recipe_id=recipe_id, recipe=recipe, comment=form["comment"],
                             base_rev=base_rev if recipe_id else None)
            return RedirectResponse(f"/r/{row['slug']}", 303)
        except store.Conflict as e:
            errors = [str(e) + " What you typed is still in the form below. Saving again"
                      " will replace the other version; it stays in the history."]
            base_rev = current["rev_no"] if current else base_rev
            status = 409
        except store.PageError as e:
            errors = [str(e)]
    return page_html(request, "recipe_edit.html", status if status != 200 else 400,
                     row=current, form=form, base_rev=base_rev, errors=errors)


@router.get("/r/{slug}")
def recipe_view(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    row = store.get(con, slug)
    if row is None:
        target = store.redirect_target(con, slug)
        if target:
            return RedirectResponse(f"/r/{target['slug']}", 303)
        return page_html(request, "recipe_missing.html", 404,
                         title=slug.replace("-", " ").capitalize())
    recipe = store.load(row)
    origin = None
    if row["import_id"] and (imp := imports.get(con, row["import_id"])):
        origin = {"imp": imp, "photos": imports.photos(con, imp["id"]),
                  "originals": imports.photos(con, imp["id"], "original")}
    return page_html(request, "recipe_view.html", row=row, recipe=recipe, origin=origin,
                     vm=view_model(con, recipe), backlinks=links.backlinks(con, "recipe", row))


@router.get("/r/{slug}/print")
def recipe_print(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    recipe = store.load(row)
    return page_html(request, "recipe_print.html", row=row, recipe=recipe,
                     vm=view_model(con, recipe))


@router.get("/r/{slug}/export.md")
def recipe_export(slug: str, con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    return Response(export.to_markdown(store.load(row)),
                    media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row['slug'])}.md"})


@router.get("/r/{slug}/export.json")
def recipe_export_template(slug: str, con: sqlite3.Connection = Depends(get_db)):
    """The Markdown with amounts left as slots, for the browser to fill when scaled."""
    row = find(con, slug)
    data = export.template(store.load(row))
    data["filename"] = row["slug"]
    return JSONResponse(data)


@router.get("/r/{slug}/edit")
def recipe_edit(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    return page_html(request, "recipe_edit.html", row=row,
                     form=forms.from_recipe(store.load(row)), base_rev=row["rev_no"], errors=[])


@router.get("/r/{slug}/history")
def recipe_history(request: Request, slug: str, con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    return page_html(request, "recipe_history.html", row=row,
                     revisions=store.revisions(con, row["id"]))


@router.get("/r/{slug}/rev/{rev_no}")
def recipe_revision(request: Request, slug: str, rev_no: int,
                    con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    rev = store.revision(con, row["id"], rev_no)
    if rev is None:
        raise HTTPException(404, "No such revision.")
    recipe = store.load(rev)
    return page_html(request, "recipe_revision.html", row=row, rev=rev, recipe=recipe,
                     vm=view_model(con, recipe))


@router.get("/r/{slug}/diff")
def recipe_diff(request: Request, slug: str, a: int, b: int,
                con: sqlite3.Connection = Depends(get_db)):
    import difflib
    row = find(con, slug)
    ra, rb = store.revision(con, row["id"], a), store.revision(con, row["id"], b)
    if ra is None or rb is None:
        raise HTTPException(404, "No such revision.")
    rows = []
    for line in difflib.unified_diff(
            export.to_markdown(store.load(ra)).split("\n"),
            export.to_markdown(store.load(rb)).split("\n"), lineterm="", n=3):
        if line.startswith(("---", "+++")):
            continue
        kind = {"+": "add", "-": "del", "@": "hunk"}.get(line[0], "ctx")
        rows.append((kind, line if kind == "hunk" else line[1:]))
    return page_html(request, "recipe_diff.html", row=row, a=ra, b=rb, rows=rows)


@router.post("/r/{slug}/restore/{rev_no}")
def recipe_restore(slug: str, rev_no: int, con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    try:
        store.restore(con, row, rev_no)
    except store.PageError as e:
        raise HTTPException(404, str(e))
    return RedirectResponse(f"/r/{row['slug']}", 303)


@router.get("/r/{slug}/delete")
def recipe_delete_confirm(request: Request, slug: str,
                          con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    return page_html(request, "recipe_delete.html", row=row,
                     revisions=len(store.revisions(con, row["id"])),
                     backlinks=links.backlinks(con, "recipe", row))


@router.post("/r/{slug}/delete")
def recipe_delete(slug: str, con: sqlite3.Connection = Depends(get_db)):
    row = find(con, slug)
    store.delete(con, row)
    if row["import_id"]:
        imports.delete_import(con, row["import_id"])   # its photos go with it
    return RedirectResponse("/recipes", 303)
