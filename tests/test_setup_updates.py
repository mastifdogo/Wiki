"""First visit, password reset, settings and the Updates page."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import ORIGIN, PASSWORD


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """A new container: database made, no password yet."""
    monkeypatch.setenv("WIKI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WIKI_ADMIN_PASSWORD_FILE", str(tmp_path / "admin-password"))
    from wiki import db
    from wiki.main import create_app
    c = db.connect()
    db.migrate(c)
    with TestClient(create_app(), base_url="https://testserver", headers=ORIGIN,
                    follow_redirects=False) as client:
        yield client, c
    c.close()


def test_without_a_password_nobody_can_choose_one(fresh):
    """A wiki with no password says how to get the generated one; the first
    visitor can't take the account by choosing it (pitfall 15)."""
    client, con = fresh
    for path in ("/", "/pages", "/recipes/import", "/login"):
        assert client.get(path).headers["location"] == "/setup"
    assert client.post("/save", data={"title": "x"}).status_code == 303   # nothing works yet
    page = client.get("/setup").text
    assert "wiki reset-admin-password" in page and "<form" not in page
    r = client.post("/setup", data={"password": PASSWORD, "confirm": PASSWORD})
    assert r.status_code == 405
    from wiki import auth
    assert not auth.has_password(con)


def test_first_boot_password_must_be_changed_at_first_sign_in(fresh, tmp_path, monkeypatch):
    from wiki import auth, cli
    client, con = fresh
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(["set-password", "--generate", "--if-unset"]) == 0
    first = out.getvalue().strip()
    assert len(first) >= 16 and auth.must_change(con)
    with contextlib.redirect_stdout(io.StringIO()) as again:      # first boot run twice keeps it
        assert cli.main(["set-password", "--generate", "--if-unset"]) == 0
    assert again.getvalue() == ""
    assert client.post("/login", data={"password": first}).status_code == 303
    assert client.get("/pages").headers["location"] == "/account/password"
    page = client.get("/account/password").text     # the skill's choose-your-password page: no sidebar
    assert "Choose your password" in page and '<div class="single">' in page and "sidebar" not in page
    r = client.post("/account/password", data={"current": first, "new": "abc", "again": "abc"})
    assert r.status_code == 400 and "at least 4" in r.text and "sidebar" not in r.text
    r = client.post("/account/password", data={"current": first, "new": "1234", "again": "1234"})
    assert r.status_code == 303 and not auth.must_change(con)
    assert client.get("/pages").status_code == 200


def test_reset_admin_password_makes_a_new_one_to_change(client, con, tmp_path, capsys):
    from wiki import auth, cli
    assert cli.main(["reset-admin-password"]) == 0
    printed = capsys.readouterr().out.split()[-1]
    assert client.get("/pages").headers["location"].startswith("/login")   # signed out
    assert client.post("/login", data={"password": PASSWORD}).status_code == 401
    assert auth.must_change(con)
    import os
    if os.geteuid() == 0:
        f = tmp_path / "admin-password"
        assert f.read_text().strip() == printed and (f.stat().st_mode & 0o777) == 0o600
    assert client.post("/login", data={"password": printed}).status_code == 303


def test_settings_page(client, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SECRET")
    assert client.get("/settings").headers["location"] == "/settings/account"
    page = client.get("/settings/claude").text
    assert "API key set" in page and "sk-ant-SECRET" not in page
    assert 'name="theme" value="dark"' in client.get("/settings/appearance").text
    assert "reset-admin-password" in client.get("/settings/account").text


SETTINGS_TABS = {"/settings/account": "account", "/settings/appearance": "appearance",
                 "/settings/claude": "claude", "/settings/docwiki": "dms", "/settings/backups": "backups",
                 "/settings/wiki": "wiki", "/settings/updates": "updates"}


@pytest.mark.parametrize("path", SETTINGS_TABS)
def test_settings_is_one_window_with_a_row_of_tabs(client, path):
    """The skill's frame: a full-width window titled Settings with a Close
    button, the tabs across its top, the current one marked, and no h1."""
    page = client.get(path).text
    assert '<header class="win-bar">' in page and '<span class="win-title">Settings</span>' in page
    assert 'class="icon-button win-close"' in page and '<div class="win-body">' in page
    assert '<nav class="tabs" aria-label="Settings">' in page
    assert page.count('aria-current="page">') == 1 + 1        # one tab, and the sidebar's link
    assert f'<a href="{path}" ' in page.split('<nav class="tabs"')[1].split("</nav>")[0]
    assert "<h1" not in page and "‹ Settings" not in page
    sidebar = page.split('<ul class="bottom">')[1].split("</ul>")[0]
    current = "Updates" if path == "/settings/updates" else "Settings"
    assert f'title="{current}" aria-current="page"' in sidebar


def test_the_rest_of_the_wiki_keeps_its_window(client):
    page = client.get("/pages", follow_redirects=True).text
    assert '<div class="window">' in page and "win-bar" not in page and 'class="tabs"' not in page
    assert 'class="topbar"' in page


def test_old_addresses_lead_to_the_tabs(client):
    assert client.get("/updates").headers["location"] == "/settings/updates"
    assert client.get("/account/password").headers["location"] == "/settings/account"


def test_updates_page_without_an_updater(client):
    page = client.get("/settings/updates").text
    assert "Updates are not set up on this machine" in page and "disabled" in page
    assert client.post("/updates/check").status_code == 303           # and nothing is written


def test_updates_page_asks_and_shows_status(client, tmp_path, monkeypatch):
    cfg, st = tmp_path / "update-config", tmp_path / "update-status"
    cfg.mkdir(), st.mkdir()
    (tmp_path / "VERSION").write_text("v1.2.3\n")
    monkeypatch.setenv("WIKI_VERSION_FILE", str(tmp_path / "VERSION"))
    (st / "status.json").write_text(json.dumps({
        "state": "error", "message": "Update failed: <b>checksum</b> mismatch",
        "finished_at": "2026-12-01T03:12:00Z"}))
    page = client.get("/settings/updates").text
    assert "v1.2.3" in page and "2026-12-01 03:12 UTC" in page
    assert "&lt;b&gt;checksum&lt;/b&gt;" in page and 'class="notice error"' in page
    assert client.post("/settings/updates/check").headers["location"] == "/settings/updates?asked=1"
    assert (cfg / "run-now").exists() and (cfg / "run-now").read_text() == ""
    assert "Asked for a check" in client.get("/settings/updates").text
    client.post("/settings/updates/auto", data={"auto": "on"})
    assert (cfg / "auto").read_text() == "on" and "checked" in client.get("/settings/updates").text
    client.post("/settings/updates/auto", data={})
    assert not (cfg / "auto").exists()


def test_a_github_token_is_handed_to_the_updater_and_never_shown(client, tmp_path):
    cfg, st = tmp_path / "update-config", tmp_path / "update-status"
    cfg.mkdir(), st.mkdir()
    token = "github_pat_" + "a" * 40
    assert "No token is saved" in client.get("/settings/updates").text
    for bad in ("", "short", "github_pat_aaaaaaaaaaaaaaaaaaaaaaaa; reboot"):
        r = client.post("/settings/updates/token", data={"token": bad})
        assert r.headers["location"] == "/settings/updates?token=bad" and not (cfg / "github-token").exists()
    assert "look like a GitHub token" in client.get("/settings/updates?token=bad").text
    assert client.post("/settings/updates/token", data={"token": f" {token}\n"}).headers["location"] == "/settings/updates?asked=1"
    req = cfg / "github-token"
    assert req.read_text() == token + "\n" and req.stat().st_mode & 0o777 == 0o600
    page = client.get("/settings/updates").text
    assert "Handing the token to the updater" in page and token not in page
    req.unlink()                                    # the updater took it
    (st / "status.json").write_text(json.dumps({"state": "ok", "message": "GitHub token saved. Up to date.", "token": "saved"}))
    page = client.get("/settings/updates").text
    assert "A token is saved" in page and 'name="clear"' in page
    client.post("/settings/updates/token", data={"clear": "1"})
    assert req.read_text() == "clear\n"


def test_every_page_has_the_frame_with_its_foot(client):
    page = client.get("/pages").text
    foot = page[page.index('<ul class="bottom">'):]
    order = [foot.index(w) for w in ("Settings", "Updates", "Theme", "Log out")]
    assert order == sorted(order)
    assert '/static/theme.js"></script>' in page and 'aria-current="page"' in page
