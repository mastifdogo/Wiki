"""The worker service: runs queued jobs, one at a time."""
from __future__ import annotations

import logging
import signal
import time

from . import jobs
from .db import connect, migrate
from .extract import imports

log = logging.getLogger("wiki.worker")
HANDLERS = {imports.JOB: imports.process}


def run_once(con) -> bool:
    """Run one due job. Returns False when there was nothing to do."""
    job = jobs.claim(con)
    if job is None:
        return False
    handler = HANDLERS.get(job["kind"])
    if handler is None:
        jobs.finish(con, job["id"], "failed", f"unknown job kind {job['kind']}")
        return True
    try:
        handler(con, job)
    except Exception as e:  # a bug in a handler must not stop the queue
        log.exception("job %s failed", job["id"])
        jobs.finish(con, job["id"], "failed", f"{type(e).__name__}: {e}")
        if job["kind"] == imports.JOB:
            imports._set(con, job["ref_id"], status="failed",
                         error="Something went wrong inside the wiki while reading this."
                               " The photos are kept; see the wiki-worker log.")
    return True


def main(poll_seconds: float = 3.0) -> None:
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
    # The HTTP library logs request lines at INFO; keep the log to our own messages.
    for noisy in ("httpx", "httpx2", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    stop = False

    def on_signal(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    con = connect()
    migrate(con)
    log.info("worker started")
    while not stop:
        if not run_once(con):
            time.sleep(poll_seconds)
    log.info("worker stopped")
