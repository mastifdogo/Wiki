"""Image attachments for pages, stored under the media folder."""
from __future__ import annotations

import io
import re
import secrets
import sqlite3
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .config import get_settings
from .db import now

MAX_BYTES = 20 * 1024 * 1024
TYPES = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png"),
         "GIF": ("image/gif", ".gif"), "WEBP": ("image/webp", ".webp")}


class AttachmentError(Exception):
    pass


def safe_name(name: str, ext: str) -> str:
    stem = Path(name.replace("\\", "/")).name.rsplit(".", 1)[0]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.") or "image"
    return stem[:80] + ext


def add(con: sqlite3.Connection, page_id: int, filename: str, data: bytes,
        source_url: str = "") -> sqlite3.Row:
    if len(data) > MAX_BYTES:
        raise AttachmentError("That file is larger than 20 MB.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format
            im.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise AttachmentError("That file is not an image this wiki can show.")
    if fmt not in TYPES:
        raise AttachmentError("Only JPEG, PNG, GIF and WebP images can be attached.")
    media_type, ext = TYPES[fmt]
    folder = get_settings().attachments_dir
    folder.mkdir(parents=True, exist_ok=True)
    stored = secrets.token_hex(16) + ext
    (folder / stored).write_bytes(data)
    cur = con.execute(
        "INSERT INTO attachments (page_id, filename, stored_name, media_type, size_bytes,"
        " created_at, source_url) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (page_id, safe_name(filename or "image", ext), stored, media_type, len(data), now(),
         source_url))
    con.commit()
    return get(con, cur.lastrowid)


def get(con: sqlite3.Connection, att_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM attachments WHERE id = ?", (att_id,)).fetchone()


def for_page(con: sqlite3.Connection, page_id: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM attachments WHERE page_id = ? ORDER BY id", (page_id,)).fetchall()


def path_of(att: sqlite3.Row) -> Path:
    return get_settings().attachments_dir / att["stored_name"]


def delete(con: sqlite3.Connection, att: sqlite3.Row) -> None:
    con.execute("DELETE FROM attachments WHERE id = ?", (att["id"],))
    con.commit()
    path_of(att).unlink(missing_ok=True)
