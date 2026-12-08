"""Recipes in the database: saving with revisions, links, tags, search."""
from __future__ import annotations

import sqlite3
from html import escape

from .. import links, markdown
from ..db import now
from ..markdown import slugify
from ..pages import Conflict, PageError, fts_query, parse_tags
from .models import Recipe, step_plain

__all__ = ["Conflict", "PageError", "parse_tags"]


def load(row: sqlite3.Row) -> Recipe:
    return Recipe.model_validate_json(row["data"])


def get(con: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM recipes WHERE slug = ?", (slug,)).fetchone()


def get_by_id(con: sqlite3.Connection, recipe_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()


def redirect_target(con: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return con.execute(
        "SELECT t.* FROM recipe_redirects r JOIN recipes t ON t.id = r.recipe_id"
        " WHERE r.slug = ?", (slug,)).fetchone()


def _index(con: sqlite3.Connection, recipe_id: int, recipe: Recipe) -> None:
    ingredients = "\n".join(
        " ".join(x for x in (g.name, i.item, i.note) if x)
        for g in recipe.groups for i in g.ingredients)
    steps = "\n".join(step_plain(s, recipe) for s in recipe.steps)
    other = "\n".join(x for x in (recipe.description, recipe.notes, recipe.source) if x)
    con.execute("DELETE FROM recipes_fts WHERE rowid = ?", (recipe_id,))
    con.execute(
        "INSERT INTO recipes_fts (rowid, title, ingredients, steps, tags, other)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (recipe_id, recipe.title, ingredients, steps, " ".join(recipe.tags), other))


def save(con: sqlite3.Connection, *, recipe_id: int | None, recipe: Recipe,
         comment: str = "", base_rev: int | None = None,
         status: str = "published") -> sqlite3.Row:
    """Create or update a recipe. Every call that changes something adds a revision."""
    slug = slugify(recipe.title)
    if not slug:
        raise PageError("A recipe needs a title with at least one letter or digit.")
    data = recipe.model_dump_json()
    t = now()
    try:
        con.execute("BEGIN IMMEDIATE")
        other = get(con, slug)
        if recipe_id is None:
            if other:
                raise PageError(f"A recipe called “{other['title']}” already exists.")
            cur = con.execute(
                "INSERT INTO recipes (slug, title, status, data, rev_no, created_at, updated_at)"
                " VALUES (?, ?, ?, '{}', 0, ?, ?)", (slug, recipe.title, status, t, t))
            recipe_id = cur.lastrowid
            old = None
        else:
            old = get_by_id(con, recipe_id)
            if old is None:
                raise PageError("That recipe no longer exists.")
            if other and other["id"] != recipe_id:
                raise PageError(f"A recipe called “{other['title']}” already exists.")
            if base_rev is not None and base_rev != old["rev_no"]:
                raise Conflict("This recipe was saved somewhere else while you were editing.")
            if old["data"] == data and old["status"] == status:
                con.execute("ROLLBACK")
                return old
            if old["slug"] != slug:
                con.execute(
                    "INSERT OR REPLACE INTO recipe_redirects (slug, recipe_id, created_at)"
                    " VALUES (?, ?, ?)", (old["slug"], recipe_id, t))
        con.execute("DELETE FROM recipe_redirects WHERE slug = ?", (slug,))
        rev_no = (old["rev_no"] if old else 0) + 1
        con.execute(
            "UPDATE recipes SET slug = ?, title = ?, status = ?, data = ?, rev_no = ?,"
            " updated_at = ? WHERE id = ?",
            (slug, recipe.title, status, data, rev_no, t, recipe_id))
        con.execute(
            "INSERT INTO recipe_revisions (recipe_id, rev_no, title, data, comment, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (recipe_id, rev_no, recipe.title, data, comment.strip()[:200], t))
        con.execute("DELETE FROM recipe_tags WHERE recipe_id = ?", (recipe_id,))
        con.executemany("INSERT INTO recipe_tags (recipe_id, tag) VALUES (?, ?)",
                        [(recipe_id, tag) for tag in recipe.tags])
        links.set_links(con, "recipe", recipe_id, markdown.extract_links(
            recipe.description + "\n\n" + recipe.notes))
        _index(con, recipe_id, recipe)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return get_by_id(con, recipe_id)


def delete(con: sqlite3.Connection, row: sqlite3.Row) -> None:
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM links WHERE src_kind = 'recipe' AND src_id = ?", (row["id"],))
        con.execute("DELETE FROM recipes_fts WHERE rowid = ?", (row["id"],))
        con.execute("DELETE FROM recipes WHERE id = ?", (row["id"],))  # cascades
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise


def revisions(con: sqlite3.Connection, recipe_id: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM recipe_revisions WHERE recipe_id = ? ORDER BY rev_no DESC",
        (recipe_id,)).fetchall()


def revision(con: sqlite3.Connection, recipe_id: int, rev_no: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM recipe_revisions WHERE recipe_id = ? AND rev_no = ?",
        (recipe_id, rev_no)).fetchone()


def restore(con: sqlite3.Connection, row: sqlite3.Row, rev_no: int) -> sqlite3.Row:
    """Bring back an old revision as a new one. The recipe keeps its current name."""
    rev = revision(con, row["id"], rev_no)
    if rev is None:
        raise PageError("No such revision.")
    recipe = load(rev)
    recipe.title = row["title"]
    return save(con, recipe_id=row["id"], recipe=recipe,
                comment=f"Restored revision {rev_no}", status=row["status"])


def all_published(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM recipes WHERE status = 'published' ORDER BY title COLLATE NOCASE"
    ).fetchall()


def search(con: sqlite3.Connection, q: str, limit: int = 30) -> list[dict]:
    query = fts_query(q)
    if not query:
        return []
    rows = con.execute(
        "SELECT r.slug, r.title,"
        " snippet(recipes_fts, -1, char(2), char(3), '…', 24) AS snip"
        " FROM recipes_fts JOIN recipes r ON r.id = recipes_fts.rowid"
        " WHERE recipes_fts MATCH ? AND r.status = 'published'"
        " ORDER BY bm25(recipes_fts, 8.0, 3.0, 1.0, 4.0, 1.0) LIMIT ?",
        (query, limit)).fetchall()
    return [{
        "slug": r["slug"], "title": r["title"],
        "snippet_html": escape(r["snip"]).replace("\x02", "<mark>").replace("\x03", "</mark>"),
    } for r in rows]
