"""First visit, password reset, settings and the Updates page."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import ORIGIN, PASSWORD


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """A new container: database made, no password yet."""
    monkeypatch.setenv("WIKI_DATA_DIR", str(tmp_path))
    from wiki import db
    from wiki.main import create_app
    c = db.connect()
    db.migrate(c)
    with TestClient(create_app(), base_url="https://testserver", headers=ORIGIN,
                    follow_redirects=False) as client:
        yield client, c
    c.close()


def test_first_visit_asks_for_a_password_then_never_again(fresh):
    client, con = fresh
    for path in ("/", "/pages", "/recipes/import", "/login"):
        assert client.get(path).headers["location"] == "/setup"
    assert client.post("/save", data={"title": "x"}).status_code == 303   # nothing works yet
    assert "Welcome to your wiki" in client.get("/setup").text
    r = client.post("/setup", data={"password": "short", "confirm": "short"})
    assert r.status_code == 400 and "at least 10" in r.text
    r = client.post("/setup", data={"password": PASSWORD, "confirm": PASSWORD + "x"})
    assert r.status_code == 400 and "not the same" in r.text
    r = client.post("/setup", data={"password": PASSWORD, "confirm": PASSWORD})
    assert r.status_code == 303 and "wiki_session" in r.headers["set-cookie"]
    assert "Secure" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    assert client.get("/pages").status_code == 200
    # a second setup is refused, signed in or not
    client.cookies.clear()
    r = client.post("/setup", data={"password": "another password", "confirm": "another password"})
    assert r.headers["location"] == "/login"
    assert client.post("/login", data={"password": "another password"}).status_code == 401
    assert client.post("/login", data={"password": PASSWORD}).status_code == 303


def test_setup_needs_same_origin(fresh):
    client, _ = fresh
    r = client.post("/setup", data={"password": PASSWORD, "confirm": PASSWORD},
                    headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_reset_admin_password_brings_back_the_first_visit(client, con):
    from wiki import cli
    assert cli.main(["reset-admin-password"]) == 0
    assert client.get("/pages").headers["location"] == "/setup"      # signed out as well
    assert client.post("/login", data={"password": PASSWORD}).status_code == 401


def test_settings_page(client, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SECRET")
    page = client.get("/settings").text
    assert "API key set" in page and "sk-ant-SECRET" not in page
    assert 'name="theme" value="dark"' in page and "reset-admin-password" in page


def test_updates_page_without_an_updater(client):
    page = client.get("/updates").text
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
    page = client.get("/updates").text
    assert "v1.2.3" in page and "2026-12-01 03:12 UTC" in page
    assert "&lt;b&gt;checksum&lt;/b&gt;" in page and 'class="notice error"' in page
    assert client.post("/updates/check").headers["location"] == "/updates?asked=1"
    assert (cfg / "run-now").exists() and (cfg / "run-now").read_text() == ""
    assert "Asked for a check" in client.get("/updates").text
    client.post("/updates/auto", data={"auto": "on"})
    assert (cfg / "auto").read_text() == "on" and "checked" in client.get("/updates").text
    client.post("/updates/auto", data={})
    assert not (cfg / "auto").exists()


def test_every_page_has_the_frame_with_its_foot(client):
    page = client.get("/pages").text
    foot = page[page.index('<ul class="bottom">'):]
    order = [foot.index(w) for w in ("Settings", "Updates", "Theme", "Log out")]
    assert order == sorted(order)
    assert '/static/theme.js"></script>' in page and 'aria-current="page"' in page
