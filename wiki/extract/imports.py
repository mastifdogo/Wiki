"""Recipe imports: storing what was uploaded, and the job that reads it."""
from __future__ import annotations

import io
import json
import logging
import secrets
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import ValidationError

from .. import jobs
from ..config import Settings, get_settings
from ..db import now
from ..recipes.models import Recipe
from . import claude
from .schema import PROMPT_VERSION

log = logging.getLogger("wiki.extract")

JOB = "recipe_import"
MAX_PHOTOS = 12
MAX_UPLOAD = 25 * 1024 * 1024
MAX_SIDE = 2000
MAX_TEXT = 60_000
WAIT_MINUTES = 5
MAX_LATER = 6           # tries when the API says "try again later"

NO_KEY = ("No API key is set, so this import is waiting. Add ANTHROPIC_API_KEY to"
          " /etc/wiki/wiki.env and restart wiki-worker, or type the recipe in by hand.")
BAD_KEY = ("The Claude API rejected the API key. Check ANTHROPIC_API_KEY in"
           " /etc/wiki/wiki.env and restart wiki-worker. This import is waiting.")


class ImportError_(Exception):
    """Something about an upload that the person can fix."""


# ---------------------------------------------------------------- spend

def month_start() -> str:
    t = datetime.now(timezone.utc)
    return t.strftime("%Y-%m-01T00:00:00Z")


def spent_this_month(con: sqlite3.Connection) -> float:
    row = con.execute("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM llm_usage WHERE at >= ?",
                      (month_start(),)).fetchone()
    return float(row["s"])


def cost(settings: Settings, input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * settings.price_input + output_tokens * settings.price_output) / 1e6


def blocked_reason(con: sqlite3.Connection, settings: Settings) -> str:
    """Why nothing can be sent to Claude right now, or ''."""
    if not settings.anthropic_api_key:
        return NO_KEY
    spent = spent_this_month(con)
    if spent >= settings.spend_cap_usd:
        return (f"This month's spend cap is reached (${spent:.2f} of"
                f" ${settings.spend_cap_usd:.2f}), so this import is waiting. It will be read"
                " next month, or when RECIPE_SPEND_CAP_USD is raised. You can still type"
                " recipes in by hand.")
    return ""


# ---------------------------------------------------------------- uploads

def normalise_photo(data: bytes) -> tuple[bytes, int, int]:
    """Upright (EXIF rotation applied), at most 2000 px on the long side, JPEG."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            im = ImageOps.exif_transpose(im)
            if im.mode != "RGB":
                im = im.convert("RGB")
            im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            out = io.BytesIO()
            im.save(out, "JPEG", quality=88)   # written without EXIF
            return out.getvalue(), im.width, im.height
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombError):
        raise ImportError_("One of the files is not a photo this wiki can read."
                           " Use JPEG or PNG photos, or a PDF.")


def pdf_pages(data: bytes) -> list[bytes]:
    """Each page of a PDF as a JPEG, using poppler's pdftoppm."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(data)
        try:
            subprocess.run(
                ["pdftoppm", "-r", "150", "-jpeg", "-l", str(MAX_PHOTOS), str(src),
                 str(Path(tmp) / "page")],
                check=True, capture_output=True, timeout=120)
        except FileNotFoundError:
            raise ImportError_("PDFs cannot be read on this machine: pdftoppm is not installed.")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise ImportError_("That PDF could not be read.")
        pages = sorted(Path(tmp).glob("page*.jpg"))
        if not pages:
            raise ImportError_("That PDF has no pages.")
        return [p.read_bytes() for p in pages]


def _store(settings: Settings, data: bytes, ext: str) -> str:
    settings.recipe_photos_dir.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + ext
    (settings.recipe_photos_dir / name).write_bytes(data)
    return name


def _new_import(con: sqlite3.Connection, kind: str, client_key: str | None = None,
                text: str = "", url: str = "") -> int:
    t = now()
    cur = con.execute(
        "INSERT INTO recipe_imports (kind, status, source_text, source_url, client_key,"
        " created_at, updated_at) VALUES (?, 'queued', ?, ?, ?, ?, ?)",
        (kind, text, url, client_key or None, t, t))
    return cur.lastrowid


def create_from_files(con: sqlite3.Connection, files: list[tuple[str, bytes]],
                      client_key: str | None = None) -> int:
    """Several photos (or one PDF) make one import, in the order given."""
    settings = get_settings()
    if client_key:
        row = con.execute("SELECT id FROM recipe_imports WHERE client_key = ?",
                          (client_key,)).fetchone()
        if row:
            return row["id"]       # the phone sent it again: same import
    if not files:
        raise ImportError_("Choose at least one photo or a PDF.")
    photos: list[tuple[str, bytes, int, int]] = []
    originals: list[tuple[str, bytes]] = []
    for name, data in files:
        if len(data) > MAX_UPLOAD:
            raise ImportError_("One of the files is larger than 25 MB.")
        if data[:5] == b"%PDF-":
            originals.append((name, data))
            for n, page in enumerate(pdf_pages(data), 1):
                jpeg, w, h = normalise_photo(page)
                photos.append((f"{name} page {n}", jpeg, w, h))
        else:
            jpeg, w, h = normalise_photo(data)
            photos.append((name, jpeg, w, h))
    if len(photos) > MAX_PHOTOS:
        raise ImportError_(f"One recipe can have at most {MAX_PHOTOS} photos or pages.")
    stored: list[str] = []
    try:
        con.execute("BEGIN IMMEDIATE")
        import_id = _new_import(con, "photos", client_key)
        t = now()
        for pos, (name, jpeg, w, h) in enumerate(photos):
            stored.append(_store(settings, jpeg, ".jpg"))
            con.execute(
                "INSERT INTO recipe_photos (import_id, kind, position, stored_name, media_type,"
                " original_name, width, height, created_at)"
                " VALUES (?, 'photo', ?, ?, 'image/jpeg', ?, ?, ?, ?)",
                (import_id, pos, stored[-1], name[:200], w, h, t))
        for pos, (name, data) in enumerate(originals):
            stored.append(_store(settings, data, ".pdf"))
            con.execute(
                "INSERT INTO recipe_photos (import_id, kind, position, stored_name, media_type,"
                " original_name, created_at) VALUES (?, 'original', ?, ?, 'application/pdf', ?, ?)",
                (import_id, pos, stored[-1], name[:200], t))
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        for name in stored:
            (settings.recipe_photos_dir / name).unlink(missing_ok=True)
        raise
    jobs.enqueue(con, JOB, import_id)
    return import_id


def create_from_text(con: sqlite3.Connection, text: str, url: str = "") -> int:
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise ImportError_("Paste the recipe text first.")
    if len(text) > MAX_TEXT:
        raise ImportError_("That is too long to be one recipe. Paste one recipe at a time.")
    import_id = _new_import(con, "web" if url else "text", text=text, url=url)
    con.commit()
    jobs.enqueue(con, JOB, import_id)
    return import_id


def get(con: sqlite3.Connection, import_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM recipe_imports WHERE id = ?", (import_id,)).fetchone()


def photos(con: sqlite3.Connection, import_id: int, kind: str = "photo") -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM recipe_photos WHERE import_id = ? AND kind = ? ORDER BY position",
        (import_id, kind)).fetchall()


def photo_path(row: sqlite3.Row) -> Path:
    return get_settings().recipe_photos_dir / row["stored_name"]


def delete_import(con: sqlite3.Connection, import_id: int) -> None:
    """Remove an import with its photos."""
    files = [photo_path(p) for p in con.execute(
        "SELECT * FROM recipe_photos WHERE import_id = ?", (import_id,))]
    con.execute("DELETE FROM jobs WHERE kind = ? AND ref_id = ?", (JOB, import_id))
    con.execute("DELETE FROM recipe_imports WHERE id = ?", (import_id,))
    con.commit()
    for f in files:
        f.unlink(missing_ok=True)


# ---------------------------------------------------------------- the job

def _set(con: sqlite3.Connection, import_id: int, **fields) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    con.execute(f"UPDATE recipe_imports SET {cols} WHERE id = ?", (*fields.values(), import_id))
    con.commit()


def _record(con: sqlite3.Connection, settings: Settings, import_id: int,
            reply: claude.Reply) -> None:
    spent = cost(settings, reply.input_tokens, reply.output_tokens)
    con.execute(
        "INSERT INTO llm_usage (import_id, at, model, prompt_version, input_tokens,"
        " output_tokens, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (import_id, now(), reply.model, PROMPT_VERSION, reply.input_tokens,
         reply.output_tokens, spent))
    con.execute(
        "UPDATE recipe_imports SET model = ?, prompt_version = ?,"
        " input_tokens = input_tokens + ?, output_tokens = output_tokens + ?,"
        " cost_usd = cost_usd + ? WHERE id = ?",
        (reply.model, PROMPT_VERSION, reply.input_tokens, reply.output_tokens, spent, import_id))
    con.commit()


def _validate(text: str) -> tuple[Recipe | None, str]:
    try:
        recipe = Recipe.model_validate_json(text)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        return None, f"{first['msg']}" + (f" (at {where})" if where else "")
    if not recipe.title.strip():
        return None, "no recipe was found in it" + (f": {recipe.notes[:200]}" if recipe.notes else "")
    return recipe, ""


def process(con: sqlite3.Connection, job: sqlite3.Row) -> None:
    """Read one import with Claude. Photos are never deleted here."""
    settings = get_settings()
    imp = get(con, job["ref_id"])
    if imp is None or imp["status"] in ("ready", "accepted", "discarded"):
        jobs.finish(con, job["id"])
        return
    reason = blocked_reason(con, settings)
    if reason:
        _set(con, imp["id"], status="waiting", wait_reason=reason)
        jobs.retry_later(con, job["id"], WAIT_MINUTES)
        return
    # The only inputs: this import's own photos, or its own text.
    jpegs = [photo_path(p).read_bytes() for p in photos(con, imp["id"])]
    text = "" if jpegs else imp["source_text"]
    _set(con, imp["id"], status="reading", wait_reason="", error="")
    client = claude.make_client(settings.anthropic_api_key)
    problem = ""
    for attempt in (1, 2):          # one retry when the answer is not valid
        try:
            reply = claude.read_recipe(client, settings.recipe_model, jpegs, text)
        except anthropic.AuthenticationError:
            _set(con, imp["id"], status="waiting", wait_reason=BAD_KEY)
            jobs.retry_later(con, job["id"], WAIT_MINUTES)
            return
        except (anthropic.RateLimitError, anthropic.APIConnectionError,
                anthropic.InternalServerError) as e:
            if job["attempts"] >= MAX_LATER:
                problem = "The Claude API could not be reached after several tries."
                break
            _set(con, imp["id"], status="waiting",
                 wait_reason="The Claude API is busy or unreachable. This import will be"
                             " tried again in a few minutes.")
            log.warning("import %s: %s, trying later", imp["id"], type(e).__name__)
            jobs.retry_later(con, job["id"], WAIT_MINUTES)
            return
        except anthropic.APIStatusError as e:
            problem = f"The Claude API refused the request ({e.status_code})."
            break
        _record(con, settings, imp["id"], reply)
        if reply.refusal:
            problem = f"Claude declined to read this: {reply.refusal}"
            break
        if reply.stop_reason == "max_tokens":
            problem = "The recipe was too long for one answer."
            break
        recipe, why = _validate(reply.text)
        if recipe:
            if imp["source_url"] and not recipe.source:
                recipe.source = imp["source_url"][:500]
            _set(con, imp["id"], status="ready", result_json=recipe.model_dump_json(),
                 draft_form="", error="")
            jobs.finish(con, job["id"])
            log.info("import %s read: %s in, %s out", imp["id"], reply.input_tokens,
                     reply.output_tokens)
            return
        problem = f"Claude's answer was not a valid recipe, twice: {why}."
        log.warning("import %s: invalid answer on attempt %s", imp["id"], attempt)
        if blocked_reason(con, settings):
            break
    _set(con, imp["id"], status="failed", error=problem)
    jobs.finish(con, job["id"], "failed", problem)


def retry(con: sqlite3.Connection, import_id: int) -> None:
    _set(con, import_id, status="queued", error="", wait_reason="")
    jobs.enqueue(con, JOB, import_id)
