"""A small local copy of which documents exist: id, title, date, tags, the
local_only mark and when each last changed. Never their text or files.

It lets [[doc:12]] show a title without asking DocWiki on every page view.
Filled by paging through the whole list once, then kept in step by asking
for what changed since the last poll. Nothing is ever deleted: DocWiki's API
deletes nothing either."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from ..db import now
from . import connection
from .connection import Unavailable

OVERLAP_MINUTES = 10    # asked again each time, in case the two clocks differ


def upsert(con: sqlite3.Connection, doc: dict) -> None:
    con.execute(
        "INSERT INTO documents (id, title, document_date, tags, local_only, updated_at, web, seen_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET title = excluded.title, document_date = excluded.document_date,"
        " tags = excluded.tags, local_only = excluded.local_only, updated_at = excluded.updated_at,"
        " web = excluded.web, seen_at = excluded.seen_at",
        (int(doc["id"]), str(doc.get("title") or ""), doc.get("document_date") or None,
         json.dumps([str(t) for t in doc.get("tags") or []]), int(bool(doc.get("local_only"))),
         str(doc.get("updated_at") or ""), str((doc.get("links") or {}).get("web") or ""), now()))


def row_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    try:
        d["tags"] = json.loads(d["tags"])
    except ValueError:
        d["tags"] = []
    d["local_only"] = bool(d["local_only"])
    return d


def get(con: sqlite3.Connection, doc_id: int) -> dict | None:
    row = con.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return row_dict(row) if row else None


def count(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]


def listing(con: sqlite3.Connection, tag: str = "", words: str = "", limit: int = 500) -> list[dict]:
    """Newest first. `words` filters on titles only: the text is in DocWiki."""
    rows = [row_dict(r) for r in con.execute(
        "SELECT * FROM documents ORDER BY COALESCE(document_date, substr(updated_at, 1, 10)) DESC, id DESC")]
    terms = words.casefold().split()
    out = []
    for d in rows:
        if tag and tag not in d["tags"]:
            continue
        if terms and not all(t in d["title"].casefold() for t in terms):
            continue
        out.append(d)
        if len(out) >= limit:
            break
    return out


def tags(con: sqlite3.Connection) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for r in con.execute("SELECT tags FROM documents"):
        try:
            for t in json.loads(r["tags"]):
                counts[t] = counts.get(t, 0) + 1
        except ValueError:
            pass
    return sorted(counts.items(), key=lambda kv: kv[0].casefold())


def last_sync(con: sqlite3.Connection) -> dict:
    return connection.get_state(con, "docwiki.sync", {}) or {}


def sync(con: sqlite3.Connection) -> dict:
    """One poll. The first pages through everything; later ones ask only for
    documents changed since the poll before. Returns what happened, which is
    also what the Settings page and `wiki doctor` show."""
    before = last_sync(con)
    started = datetime.now(timezone.utc)
    since = ""
    if before.get("full_done") and before.get("polled_from"):
        since = before["polled_from"]
    result = {"at": now(), "full_done": bool(before.get("full_done")),
              "polled_from": before.get("polled_from", ""), "last_ok": before.get("last_ok", "")}
    try:
        docs = connection.call(con, lambda dw: list(dw.documents(updated_since=since, page_size=100)),
                               timeout=60, deep=True)
    except Unavailable as exc:
        result.update(ok=False, kind=exc.problem.kind, message=exc.problem.title,
                      causes=exc.problem.causes)
        connection.set_state(con, "docwiki.sync", result)
        return result
    for doc in docs:
        upsert(con, doc)
    con.commit()
    result.update(ok=True, kind="", full_done=True, last_ok=now(), changed=len(docs), full=not since,
                  message=(f"{len(docs)} documents read" if not since else f"{len(docs)} changed"),
                  polled_from=(started - timedelta(minutes=OVERLAP_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    connection.set_state(con, "docwiki.sync", result)
    return result
