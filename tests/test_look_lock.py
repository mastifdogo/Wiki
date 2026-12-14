"""The look lock: an update changes only the admin pages' look. The wiki's
stylesheets, themes, icons and the web server's configuration stay as they
are (deploy/look.lock, tools/look_lock.py, the check in deploy/wiki-update)."""
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
ADMIN_CSS = '<link rel="stylesheet" href="/static/admin.css">'


def test_the_locked_files_are_unchanged():
    r = subprocess.run([sys.executable, str(REPO / "tools" / "look_lock.py")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_admin_stylesheet_is_not_locked_and_the_rest_is():
    locked = {ln.split("  ", 1)[1] for ln in (REPO / "deploy/look.lock").read_text().splitlines()}
    assert "wiki/static/admin.css" not in locked
    for f in ("wiki/static/app.css", "wiki/static/wiki.css", "wiki/static/theme.js",
              "wiki/static/capture/capture.css", "deploy/wiki-tls"):
        assert f in locked


def test_no_page_brings_its_own_styling():
    """Styling lives in the stylesheets, where the lock sees it."""
    for t in (REPO / "wiki/templates").glob("*.html"):
        text = t.read_text()
        assert "<style" not in text and "style=" not in text, t.name


@pytest.mark.parametrize("path", ["/settings/account", "/settings/appearance", "/settings/claude",
                                  "/settings/docwiki", "/settings/backups", "/settings/wiki",
                                  "/settings/updates"])
def test_admin_pages_load_the_admin_stylesheet(client, path):
    page = client.get(path).text
    assert ADMIN_CSS in page and '<body class="admin">' in page


@pytest.mark.parametrize("path", ["/pages", "/recipes", "/tags", "/wanted", "/search?q=x", "/new"])
def test_the_rest_of_the_wiki_does_not(client, path):
    r = client.get(path, follow_redirects=True)
    assert r.status_code == 200 and ADMIN_CSS not in r.text
