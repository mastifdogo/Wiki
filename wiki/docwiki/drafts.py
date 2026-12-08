"""Draft pages: a summary DocWiki's Claude writes about the documents with
one tag or from one correspondent. What comes back is a draft, marked
"written by Claude, unchecked", and is not a wiki page until a person
accepts it. The note, model and prompt stay with the page afterwards.

Only ever asked for when a person presses the button."""
from __future__ import annotations

import json
import sqlite3

from ..db import now
from . import connection, mirror
from .connection import Problem, Unavailable
from .documents import brief

KINDS = {"tag": "tag", "correspondent": "correspondent"}
TIMEOUT = 300


def load(row: sqlite3.Row) -> dict:
    d = dict(row)
    try:
        d["documents"] = json.loads(d["documents"])
    except ValueError:
        d["documents"] = []
    return d


def get(con: sqlite3.Connection, draft_id: int) -> dict | None:
    row = con.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    return load(row) if row else None


def waiting(con: sqlite3.Connection) -> list[dict]:
    return [load(r) for r in con.execute("SELECT * FROM drafts WHERE status = 'unchecked' ORDER BY id DESC")]


def for_page(con: sqlite3.Connection, page_id: int) -> dict | None:
    """Where a page first came from, if it began as one of these drafts."""
    row = con.execute("SELECT * FROM drafts WHERE page_id = ? AND status = 'accepted' ORDER BY id LIMIT 1",
                      (page_id,)).fetchone()
    return load(row) if row else None


def request(con: sqlite3.Connection, kind: str, value: str) -> dict:
    """One call to DocWiki's summaries. Raises Unavailable with words to show."""
    value = value.strip()
    if kind not in KINDS or not value:
        raise Unavailable(Problem("other", "Choose a tag or a correspondent",
                                  "A summary is written about the documents with one tag, or from one"
                                  " correspondent."))
    try:
        result = connection.call(con, lambda dw: dw.summary(kind, value), timeout=TIMEOUT)
    except Unavailable as exc:
        p = exc.problem
        if p.http == 503:
            raise Unavailable(Problem(
                "later", "DocWiki cannot write a summary right now",
                "DocWiki answered 503: its monthly spending limit for Claude is reached, it has no API key,"
                " or Claude could not be reached. Nothing was written. Try again later, or raise the limit"
                " in DocWiki.", retry=True, http=503)) from None
        if p.http == 404:
            raise Unavailable(Problem("other", f"No documents to summarise for that {kind}",
                                      f"DocWiki has no usable documents with the {kind} “{value}”. Documents"
                                      " marked local only are never given to Claude.", http=404)) from None
        if p.http == 422:
            raise Unavailable(Problem("other", "Claude declined to write this summary",
                                      "DocWiki's Claude declined. Nothing was written.", http=422)) from None
        raise
    docs = [d for d in result.get("documents") or [] if isinstance(d, dict) and "id" in d]
    for doc in docs:
        if "title" in doc:
            mirror.upsert(con, doc)
    markdown = str(result.get("markdown") or "")
    kept = [{k: brief(d)[k] for k in ("id", "title", "document_date", "local_only")} for d in docs]
    cur = con.execute(
        "INSERT INTO drafts (kind, value, title, markdown, original, note, model, prompt, documents,"
        " withheld_local_only, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kind, value, value[:1].upper() + value[1:], markdown, markdown, str(result.get("note") or ""),
         str(result.get("model") or ""), str(result.get("prompt") or ""), json.dumps(kept),
         int(result.get("withheld_local_only") or 0), now()))
    con.commit()
    return get(con, cur.lastrowid)


def keep_edit(con: sqlite3.Connection, draft_id: int, title: str, markdown: str) -> None:
    con.execute("UPDATE drafts SET title = ?, markdown = ? WHERE id = ? AND status = 'unchecked'",
                (title.strip(), markdown.replace("\r\n", "\n"), draft_id))
    con.commit()


def accept(con: sqlite3.Connection, draft: dict, tags: list[str]) -> sqlite3.Row:
    """A person has checked it: it becomes a wiki page. Raises pages.PageError."""
    from .. import pages
    page = pages.save(con, page_id=None, title=draft["title"], body=draft["markdown"], tags=tags,
                      comment=f"Accepted from a draft written by Claude in DocWiki ({draft['model']})")
    con.execute("UPDATE drafts SET status = 'accepted', page_id = ?, accepted_at = ? WHERE id = ?",
                (page["id"], now(), draft["id"]))
    con.commit()
    return page


def discard(con: sqlite3.Connection, draft_id: int) -> None:
    con.execute("UPDATE drafts SET status = 'discarded' WHERE id = ? AND status = 'unchecked'", (draft_id,))
    con.commit()
