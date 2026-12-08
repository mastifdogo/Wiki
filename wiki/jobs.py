"""A small job queue in SQLite, run by the worker service."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from .db import now

STALE_MINUTES = 20


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def later(minutes: float) -> str:
    return _iso(datetime.now(timezone.utc) + timedelta(minutes=minutes))


def enqueue(con: sqlite3.Connection, kind: str, ref_id: int) -> int:
    t = now()
    cur = con.execute(
        "INSERT INTO jobs (kind, ref_id, status, run_after, created_at, updated_at)"
        " VALUES (?, ?, 'queued', ?, ?, ?)", (kind, ref_id, t, t, t))
    con.commit()
    return cur.lastrowid


def claim(con: sqlite3.Connection) -> sqlite3.Row | None:
    """Take the next job that is due. A job left 'running' by a worker that
    died is put back first."""
    t = now()
    stale = _iso(datetime.now(timezone.utc) - timedelta(minutes=STALE_MINUTES))
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("UPDATE jobs SET status = 'queued', updated_at = ? WHERE status = 'running'"
                    " AND updated_at < ?", (t, stale))
        job = con.execute(
            "SELECT * FROM jobs WHERE status = 'queued' AND run_after <= ?"
            " ORDER BY run_after, id LIMIT 1", (t,)).fetchone()
        if job:
            con.execute("UPDATE jobs SET status = 'running', attempts = attempts + 1,"
                        " updated_at = ? WHERE id = ?", (t, job["id"]))
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return con.execute("SELECT * FROM jobs WHERE id = ?", (job["id"],)).fetchone() if job else None


def finish(con: sqlite3.Connection, job_id: int, status: str = "done", error: str = "") -> None:
    con.execute("UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error[:500], now(), job_id))
    con.commit()


def retry_later(con: sqlite3.Connection, job_id: int, minutes: float) -> None:
    con.execute("UPDATE jobs SET status = 'queued', run_after = ?, updated_at = ? WHERE id = ?",
                (later(minutes), now(), job_id))
    con.commit()


def wake(con: sqlite3.Connection, kind: str, ref_id: int) -> None:
    """Make a waiting job due now."""
    t = now()
    con.execute("UPDATE jobs SET run_after = ?, updated_at = ? WHERE kind = ? AND ref_id = ?"
                " AND status = 'queued'", (t, t, kind, ref_id))
    con.commit()
