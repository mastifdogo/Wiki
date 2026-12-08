"""Pages: saving with revisions, links, tags, rename, search."""
from __future__ import annotations

import difflib
import re
import sqlite3
from html import escape

from . import links, markdown
from .db import now
from .markdown import slugify


class PageError(Exception):
    pass


class Conflict(PageError):
    """Someone (another tab) saved the page since the form was opened."""


def parse_tags(text: str) -> list[str]:
    out = []
    for raw in re.split(r"[,\n]", text):
        tag = re.sub(r"\s+", " ", raw).strip().lstrip("#").casefold()
        if tag and tag not in out:
            out.append(tag[:50])
    return sorted(out)


def get(con: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM pages WHERE slug = ?", (slug,)).fetchone()


def get_by_id(con: sqlite3.Connection, page_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()


def redirect_target(con: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return con.execute(
        "SELECT p.* FROM redirects r JOIN pages p ON p.id = r.page_id WHERE r.slug = ?",
        (slug,),
    ).fetchone()


def tags_of(con: sqlite3.Connection, page_id: int) -> list[str]:
    return [r["tag"] for r in con.execute(
        "SELECT tag FROM page_tags WHERE page_id = ? ORDER BY tag", (page_id,))]


def save(con: sqlite3.Connection, *, page_id: int | None, title: str, body: str,
         tags: list[str], comment: str = "", base_rev: int | None = None) -> sqlite3.Row:
    """Create or update a page. Every call that changes something adds a revision."""
    title = re.sub(r"\s+", " ", title).strip()
    slug = slugify(title)
    if not slug:
        raise PageError("A page needs a title with at least one letter or digit.")
    body = body.replace("\r\n", "\n")
    t = now()
    try:
        con.execute("BEGIN IMMEDIATE")
        other = get(con, slug)
        if page_id is None:
            if other:
                raise PageError(f"A page called “{other['title']}” already exists.")
            cur = con.execute(
                "INSERT INTO pages (slug, title, body, rev_no, created_at, updated_at)"
                " VALUES (?, ?, '', 0, ?, ?)", (slug, title, t, t))
            page_id = cur.lastrowid
            old = None
        else:
            old = get_by_id(con, page_id)
            if old is None:
                raise PageError("That page no longer exists.")
            if other and other["id"] != page_id:
                raise PageError(f"A page called “{other['title']}” already exists.")
            if base_rev is not None and base_rev != old["rev_no"]:
                raise Conflict("This page was saved somewhere else while you were editing.")
            if (old["title"] == title and old["body"] == body
                    and tags_of(con, page_id) == tags):
                con.execute("ROLLBACK")
                return old
            if old["slug"] != slug:
                con.execute(
                    "INSERT OR REPLACE INTO redirects (slug, page_id, created_at)"
                    " VALUES (?, ?, ?)", (old["slug"], page_id, t))
        # The new name is a real page now, so it can't also be a redirect.
        con.execute("DELETE FROM redirects WHERE slug = ?", (slug,))
        rev_no = (old["rev_no"] if old else 0) + 1
        con.execute(
            "UPDATE pages SET slug = ?, title = ?, body = ?, rev_no = ?, updated_at = ?"
            " WHERE id = ?", (slug, title, body, rev_no, t, page_id))
        con.execute(
            "INSERT INTO page_revisions (page_id, rev_no, title, body, tags, comment, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (page_id, rev_no, title, body, ", ".join(tags), comment.strip()[:200], t))
        con.execute("DELETE FROM page_tags WHERE page_id = ?", (page_id,))
        con.executemany("INSERT INTO page_tags (page_id, tag) VALUES (?, ?)",
                        [(page_id, tag) for tag in tags])
        links.set_links(con, "page", page_id, markdown.extract_links(body))
        con.execute("DELETE FROM pages_fts WHERE rowid = ?", (page_id,))
        con.execute("INSERT INTO pages_fts (rowid, title, body, tags) VALUES (?, ?, ?, ?)",
                    (page_id, title, body, " ".join(tags)))
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return get_by_id(con, page_id)


def delete(con: sqlite3.Connection, page: sqlite3.Row) -> list[str]:
    """Remove a page with its history, tags, redirects and attachment records.
    Returns the stored names of its attachment files, for the caller to remove.
    Links to it from other pages stay as written and show up as wanted."""
    try:
        con.execute("BEGIN IMMEDIATE")
        files = [r["stored_name"] for r in con.execute(
            "SELECT stored_name FROM attachments WHERE page_id = ?", (page["id"],))]
        con.execute("DELETE FROM links WHERE src_kind = 'page' AND src_id = ?", (page["id"],))
        con.execute("DELETE FROM pages_fts WHERE rowid = ?", (page["id"],))
        con.execute("DELETE FROM pages WHERE id = ?", (page["id"],))  # cascades
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return files


def render(con: sqlite3.Connection, text: str) -> str:
    return links.render(con, text)


def backlinks(con: sqlite3.Connection, page: sqlite3.Row) -> list[dict]:
    return links.backlinks(con, "page", page)


def revisions(con: sqlite3.Connection, page_id: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM page_revisions WHERE page_id = ? ORDER BY rev_no DESC",
        (page_id,)).fetchall()


def revision(con: sqlite3.Connection, page_id: int, rev_no: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM page_revisions WHERE page_id = ? AND rev_no = ?",
        (page_id, rev_no)).fetchone()


def restore(con: sqlite3.Connection, page: sqlite3.Row, rev_no: int) -> sqlite3.Row:
    """Bring back an old revision's text and tags as a new revision.
    The page keeps its current name."""
    rev = revision(con, page["id"], rev_no)
    if rev is None:
        raise PageError("No such revision.")
    return save(con, page_id=page["id"], title=page["title"], body=rev["body"],
                tags=parse_tags(rev["tags"]), comment=f"Restored revision {rev_no}")


def diff_rows(a: sqlite3.Row, b: sqlite3.Row) -> list[tuple[str, str]]:
    """(kind, line) pairs; kind is 'add', 'del', 'ctx' or 'hunk'."""
    def doc(r):
        return [f"Title: {r['title']}", f"Tags: {r['tags']}", ""] + r["body"].split("\n")
    out = []
    for line in difflib.unified_diff(doc(a), doc(b), lineterm="", n=3):
        if line.startswith(("---", "+++")):
            continue
        kind = {"+": "add", "-": "del", "@": "hunk"}.get(line[0], "ctx")
        out.append((kind, line if kind == "hunk" else line[1:]))
    return out


def fts_query(q: str) -> str:
    """Every word must match, the last one as a prefix. Nothing the user
    types is passed to FTS5 as syntax."""
    words = re.findall(r"\w+", q, flags=re.UNICODE)
    if not words:
        return ""
    parts = [f'"{w}"' for w in words]
    parts[-1] += "*"
    return " ".join(parts)


def search(con: sqlite3.Connection, q: str, limit: int = 30) -> list[dict]:
    query = fts_query(q)
    if not query:
        return []
    rows = con.execute(
        "SELECT p.slug, p.title, p.updated_at,"
        " snippet(pages_fts, 1, char(2), char(3), '…', 24) AS snip"
        " FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid"
        " WHERE pages_fts MATCH ? ORDER BY bm25(pages_fts, 8.0, 1.0, 4.0) LIMIT ?",
        (query, limit)).fetchall()
    return [{
        "slug": r["slug"], "title": r["title"], "updated_at": r["updated_at"],
        "snippet_html": escape(r["snip"]).replace("\x02", "<mark>").replace("\x03", "</mark>"),
    } for r in rows]
