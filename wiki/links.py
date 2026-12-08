"""[[links]] between pages and recipes: resolving, backlinks, wanted."""
from __future__ import annotations

import sqlite3
from urllib.parse import quote

from . import markdown
from .markdown import WikiLink

URL = {"page": "/p/", "recipe": "/r/"}
_TABLES = {"page": ("pages", "redirects", "page_id"),
           "recipe": ("recipes", "recipe_redirects", "recipe_id")}


def find(con: sqlite3.Connection, kind: str, slug: str) -> sqlite3.Row | None:
    """The page or recipe a name leads to, following a rename."""
    table, redirects, fk = _TABLES[kind]
    row = con.execute(f"SELECT * FROM {table} WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        row = con.execute(
            f"SELECT t.* FROM {redirects} r JOIN {table} t ON t.id = r.{fk} WHERE r.slug = ?",
            (slug,)).fetchone()
    if row is not None and kind == "recipe" and row["status"] != "published":
        return None
    return row


def resolver(con: sqlite3.Connection):
    """Turns [[Name]] and [[recipe:Name]] into links; missing ones get the
    'wanted' style and lead to the form that creates them."""
    def resolve(link: WikiLink):
        if link.kind == "doc":
            from .docwiki import documents
            words, known, local_only = documents.link_text(con, int(link.key))
            css = "wikilink doclink" + ("" if known else " unknown") + (" localonly" if local_only else "")
            return f"/doc/{link.key}", link.label or words, css
        if link.kind not in URL:
            return None
        row = find(con, link.kind, link.key)
        text = link.label or link.name
        if row:
            css = "wikilink" if link.kind == "page" else "wikilink recipelink"
            return URL[link.kind] + row["slug"], text, css
        new = "/new" if link.kind == "page" else "/recipes/new"
        return f"{new}?title={quote(link.name)}", text, "wikilink wanted"
    return resolve


def render(con: sqlite3.Connection, text: str) -> str:
    return markdown.render(text, resolver(con))


def set_links(con: sqlite3.Connection, src_kind: str, src_id: int,
              links: list[WikiLink]) -> None:
    con.execute("DELETE FROM links WHERE src_kind = ? AND src_id = ?", (src_kind, src_id))
    con.executemany(
        "INSERT OR IGNORE INTO links (src_kind, src_id, target_kind, target_key, target_label)"
        " VALUES (?, ?, ?, ?, ?)",
        [(src_kind, src_id, l.kind, l.key, l.name) for l in links])


def _source(con: sqlite3.Connection, kind: str, src_id: int) -> dict | None:
    table = _TABLES[kind][0]
    row = con.execute(f"SELECT slug, title FROM {table} WHERE id = ?", (src_id,)).fetchone()
    if row is None:
        return None
    return {"kind": kind, "url": URL[kind] + row["slug"], "title": row["title"]}


def backlinks(con: sqlite3.Connection, kind: str, row: sqlite3.Row) -> list[dict]:
    """Pages and recipes that link to this one, by its name or an earlier one."""
    _, redirects, fk = _TABLES[kind]
    keys = [row["slug"]] + [r["slug"] for r in con.execute(
        f"SELECT slug FROM {redirects} WHERE {fk} = ?", (row["id"],))]
    marks = ",".join("?" * len(keys))
    out = []
    for r in con.execute(
            f"SELECT DISTINCT src_kind, src_id FROM links WHERE target_kind = ?"
            f" AND target_key IN ({marks})", [kind] + keys):
        if (r["src_kind"], r["src_id"]) == (kind, row["id"]):
            continue
        src = _source(con, r["src_kind"], r["src_id"])
        if src:
            out.append(src)
    return sorted(out, key=lambda s: (s["kind"], s["title"].casefold()))


def wanted(con: sqlite3.Connection) -> list[dict]:
    """Pages that are linked to but do not exist."""
    rows = con.execute(
        "SELECT src_kind, src_id, target_key, target_label FROM links"
        " WHERE target_kind = 'page'"
        " AND target_key NOT IN (SELECT slug FROM pages)"
        " AND target_key NOT IN (SELECT slug FROM redirects)").fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        src = _source(con, r["src_kind"], r["src_id"])
        if src:
            item = out.setdefault(r["target_key"], {"name": r["target_label"], "from": []})
            item["from"].append(src)
    for item in out.values():
        item["from"].sort(key=lambda s: s["title"].casefold())
    return sorted(out.values(), key=lambda w: (-len(w["from"]), w["name"].casefold()))
