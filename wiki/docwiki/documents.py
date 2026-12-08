"""Documents as the wiki shows them: search results, one document, its files."""
from __future__ import annotations

import html
import re
import sqlite3

from markupsafe import Markup

from . import connection, mirror
from .connection import Problem, Unavailable

UNREAD = "[?]"      # DocWiki's mark for a character nobody could read. Shown, never repaired.


def mark_unread(text: str) -> Markup:
    """Text made safe for a page, with every [?] highlighted and otherwise untouched."""
    safe = html.escape(text or "", quote=False)
    return Markup(safe.replace(html.escape(UNREAD), '<mark class="unread" title="Could not be read">[?]</mark>'))


def safe_snippet(snippet_html: str, snippet: str = "") -> Markup:
    """DocWiki says snippet_html is escaped apart from <mark>. Not taken on
    trust: everything is escaped again here, and only the marks put back."""
    if not snippet_html:
        return mark_unread(snippet)
    out = []
    for piece in re.split(r"(</?mark>)", snippet_html):
        if piece in ("<mark>", "</mark>"):
            out.append(piece)
        else:
            out.append(html.escape(html.unescape(piece), quote=False))
    return Markup("".join(out))


def brief(doc: dict) -> dict:
    """What lists and search results need, from the API's answer or the mirror."""
    return {"id": int(doc["id"]), "title": doc.get("title") or f"Document {doc['id']}",
            "document_date": doc.get("document_date") or "", "tags": list(doc.get("tags") or []),
            "local_only": bool(doc.get("local_only")),
            "correspondent": doc.get("correspondent") or "", "doc_type": doc.get("doc_type") or "",
            "snippet": safe_snippet(doc.get("snippet_html") or "", doc.get("snippet") or "")}


def search(con: sqlite3.Connection, q: str, limit: int = 20) -> tuple[list[dict], Problem | None, bool]:
    """(results, problem, titles_only). The words are searched in DocWiki, which
    holds the text. If it cannot be asked, titles from the mirror are searched
    instead and the problem is returned to be shown beside them."""
    if connection.config() is None:
        return [], None, False
    try:
        docs = connection.call(con, lambda dw: list(dw.documents(q=q, page_size=limit, max_results=limit)),
                               timeout=15)
    except Unavailable as exc:
        return [brief(d) for d in mirror.listing(con, words=q, limit=limit)], exc.problem, True
    for doc in docs:                    # what DocWiki just said is newer than the mirror
        mirror.upsert(con, doc)
    con.commit()
    return [brief(d) for d in docs], None, False


def load(con: sqlite3.Connection, doc_id: int) -> dict:
    """One document with its text, page by page. Raises Unavailable."""
    doc = connection.call(con, lambda dw: dw.document(doc_id))
    mirror.upsert(con, doc)
    con.commit()
    return doc


def backlinks(con: sqlite3.Connection, doc_id: int) -> list[dict]:
    """Wiki pages and recipes that cite this document."""
    from .. import links
    out = []
    for r in con.execute("SELECT DISTINCT src_kind, src_id FROM links WHERE target_kind = 'doc'"
                         " AND target_key = ?", (str(doc_id),)):
        src = links._source(con, r["src_kind"], r["src_id"])
        if src:
            out.append(src)
    return sorted(out, key=lambda s: (s["kind"], s["title"].casefold()))


def link_text(con: sqlite3.Connection, doc_id: int) -> tuple[str, bool, bool]:
    """(words for a [[doc:N]] link, known, local_only): the title and date from the mirror."""
    doc = mirror.get(con, doc_id)
    if doc is None:
        return f"Document {doc_id}", False, False
    title = doc["title"] or f"Document {doc_id}"
    return (f"{title} ({doc['document_date']})" if doc["document_date"] else title), True, doc["local_only"]
