"""Questions about the documents. DocWiki answers them (it calls Claude, on
its own budget, from its own documents); this wiki only passes the question
on, when a person presses the button, and keeps what came back.

Never called on a timer or by opening a page."""
from __future__ import annotations

import json
import re
import sqlite3

from ..db import now
from . import connection, mirror
from .documents import brief

ASK_TIMEOUT = 300           # seconds; DocWiki says up to a minute or two
# What counts as an answer worth keeping instead of asking again. Not kept as
# final: documents_only (Claude was unavailable) and error.
FINAL = ("answered", "not_found", "no_match", "refused")
STATUSES = FINAL + ("documents_only", "error")


def key_of(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().casefold()


def _docs(items) -> str:
    out = []
    for d in items or []:
        if isinstance(d, dict) and "id" in d:
            b = brief(d)
            out.append({k: b[k] for k in ("id", "title", "document_date", "local_only")})
    return json.dumps(out)


def load(row: sqlite3.Row) -> dict:
    q = dict(row)
    for name in ("cited", "retrieved"):
        try:
            q[name] = json.loads(q[name])
        except ValueError:
            q[name] = []
    return q


def get(con: sqlite3.Connection, question_id: int) -> dict | None:
    row = con.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    return load(row) if row else None


def saved_answer(con: sqlite3.Connection, question: str) -> dict | None:
    """The newest kept answer to the same question, so it is not paid for twice."""
    marks = ",".join("?" * len(FINAL))
    row = con.execute(f"SELECT * FROM questions WHERE key = ? AND status IN ({marks})"
                      " ORDER BY id DESC LIMIT 1", (key_of(question), *FINAL)).fetchone()
    return load(row) if row else None


def history(con: sqlite3.Connection, limit: int = 50) -> list[dict]:
    return [load(r) for r in con.execute("SELECT * FROM questions ORDER BY id DESC LIMIT ?", (limit,))]


def ask(con: sqlite3.Connection, question: str) -> dict:
    """One call to DocWiki's ask. Raises connection.Unavailable when DocWiki
    could not be asked at all (nothing is saved then)."""
    question = re.sub(r"\s+", " ", question).strip()
    result = connection.call(con, lambda dw: dw.ask(question), timeout=ASK_TIMEOUT)
    status = str(result.get("status") or "error")
    if status not in STATUSES:
        status = "error"
    for doc in list(result.get("cited") or []) + list(result.get("retrieved") or []):
        if isinstance(doc, dict) and "id" in doc and "title" in doc:
            mirror.upsert(con, doc)             # so that citations show their titles
    cur = con.execute(
        "INSERT INTO questions (question, key, status, answer, note, cited, retrieved,"
        " withheld_local_only, docwiki_id, asked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (question, key_of(question), status, str(result.get("answer") or ""), str(result.get("note") or ""),
         _docs(result.get("cited")), _docs(result.get("retrieved")),
         int(result.get("withheld_local_only") or 0),
         result.get("id") if isinstance(result.get("id"), int) else None, now()))
    con.commit()
    return get(con, cur.lastrowid)


STOP = set("a an and are as at be by did do does for from has have how i in is it my of on or our the to was"
           " were what when where which who why will with much many".split())


def local_matches(con: sqlite3.Connection, question: str, limit: int = 6) -> dict:
    """Keyword matches in wiki pages and recipes, to show beside an answer.
    They are not part of it: DocWiki's answers cover documents only."""
    from .. import pages
    from ..recipes import store as recipes
    words = [w for w in re.findall(r"\w+", question.casefold()) if len(w) > 2 and w not in STOP][:8]
    found = {"pages": {}, "recipes": {}}
    for w in words:
        for r in pages.search(con, w, limit=limit):
            found["pages"].setdefault(r["slug"], r)
        for r in recipes.search(con, w, limit=limit):
            found["recipes"].setdefault(r["slug"], r)
    return {k: list(v.values())[:limit] for k, v in found.items()}


def page_text(q: dict) -> tuple[str, str]:
    """A title and Markdown for "save as page": the question, the answer with
    its citations, and where it came from."""
    lines = [f"**Question:** {q['question']}", "", q["answer"].strip() or "_No answer was given._", ""]
    if q["note"]:
        lines += [f"> Note from DocWiki: {q['note']}", ""]
    lines += [f"_Answered by Claude inside DocWiki on {q['asked_at'][:10]}, from the documents cited."
              " Not checked by a person._"]
    return q["question"].rstrip("?").strip()[:150] or "Answer", "\n".join(lines) + "\n"
