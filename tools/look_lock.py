#!/usr/bin/env python3
"""The look lock: the wiki's look and its web server stay as they are.

Updates may restyle only the admin pages (Settings, Updates, first setup),
whose styling lives in wiki/static/admin.css. Everything that makes the rest
of the wiki look the way it does, and the web server's (Caddy's) setup, is
listed with its SHA-256 in deploy/look.lock:

    python3 tools/look_lock.py          check the files still match (CI, release build)
    python3 tools/look_lock.py --write  record the files as they are now

--write is only for when Marcus has asked for the look itself to change. A
container refuses a release whose lock differs from the installed one unless
root runs `wiki-update --accept-look` (see deploy/wiki-update).
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "deploy" / "look.lock"

# What is locked. Globs, relative to the repository. admin.css is never here.
LOCKED = [
    "wiki/static/app.css",                 # the shared design: colours, type, layout
    "wiki/static/wiki.css",                # pages and recipes
    "wiki/static/theme.js",                # light, dark and system themes
    "wiki/static/capture/capture.css",     # the phone capture app
    "wiki/static/capture/manifest.webmanifest",
    "wiki/static/capture/icon-*.png",
    "deploy/wiki-tls",                     # the web server: Caddy's configuration
]
ADMIN_ONLY = "wiki/static/admin.css"


def files() -> list[str]:
    out: set[str] = set()
    for pattern in LOCKED:
        hits = sorted(ROOT.glob(pattern))
        if not hits:
            sys.exit(f"look lock: nothing matches {pattern}")
        out.update(p.relative_to(ROOT).as_posix() for p in hits)
    assert ADMIN_ONLY not in out
    return sorted(out)


def render() -> str:
    return "".join(f"{hashlib.sha256((ROOT / f).read_bytes()).hexdigest()}  {f}\n" for f in files())


def main() -> int:
    if sys.argv[1:] == ["--write"]:
        LOCK.write_text(render())
        print(f"wrote {LOCK.relative_to(ROOT)}")
        return 0
    if sys.argv[1:]:
        print(__doc__, file=sys.stderr)
        return 2
    want = LOCK.read_text() if LOCK.exists() else ""
    if want == render():
        return 0
    old = dict(reversed(line.split("  ", 1)) for line in want.splitlines())
    new = dict(reversed(line.split("  ", 1)) for line in render().splitlines())
    for f in sorted(set(old) | set(new)):
        if old.get(f) != new.get(f):
            print(f"look lock: {f} changed", file=sys.stderr)
    print("Updates may change only the admin pages' look (wiki/static/admin.css).\n"
          "Put the change back, or, if Marcus asked for the look to change, run\n"
          "  python3 tools/look_lock.py --write", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
