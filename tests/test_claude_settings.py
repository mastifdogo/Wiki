"""The API key and the monthly cap on the Settings page."""
import logging
import stat

import pytest

KEY = "sk-ant-api03-" + "A1b2C3d4" * 6


@pytest.fixture()
def api(monkeypatch):
    """What the Claude API says about a key; the tests never reach it."""
    from wiki.extract import claude
    seen = {"keys": [], "answer": "ok"}

    def key_state(key):
        seen["keys"].append(key)
        return seen["answer"]

    monkeypatch.setattr(claude, "key_state", key_state)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return seen


def test_saving_a_key(client, api, caplog):
    from wiki import config
    caplog.set_level(logging.DEBUG)
    page = client.get("/settings/claude").text
    assert "No API key" in page and 'type="password"' in page
    r = client.post("/settings/claude", data={"action": "key", "api_key": f"  {KEY}\n"})
    assert r.status_code == 303 and r.headers["location"] == "/settings/claude?said=ok"
    assert KEY not in r.headers["location"]
    assert api["keys"] == [KEY]
    s = config.get_settings()
    assert s.anthropic_api_key == KEY and s.key_from == "page"
    f = config.claude_file()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    page = client.get(r.headers["location"]).text
    assert "API key set" in page and "accepts it" in page and "Forget the saved key" in page
    assert KEY not in page and KEY[-6:] not in page
    assert KEY not in caplog.text and KEY not in repr(s)


def test_a_rejected_key_is_not_saved(client, api):
    from wiki import config
    api["answer"] = "rejected"
    r = client.post("/settings/claude", data={"action": "key", "api_key": KEY})
    assert r.status_code == 422 and "does not accept that key" in r.text and KEY not in r.text
    assert not config.claude_file().exists() and config.get_settings().anthropic_api_key == ""


def test_a_key_that_cannot_be_checked_is_saved_with_a_warning(client, api):
    from wiki import config
    api["answer"] = "unknown"
    r = client.post("/settings/claude", data={"action": "key", "api_key": KEY})
    assert r.headers["location"] == "/settings/claude?said=unknown"
    assert config.get_settings().anthropic_api_key == KEY
    assert "could not be reached" in client.get(r.headers["location"]).text


@pytest.mark.parametrize("bad", ["", "short", "two words " * 4, "sk-ant-" + "é" * 30])
def test_nonsense_is_refused_without_asking_the_api(client, api, bad):
    r = client.post("/settings/claude", data={"action": "key", "api_key": bad})
    assert r.status_code == 422 and api["keys"] == []


def test_forgetting_falls_back_to_the_settings_file(client, api, monkeypatch):
    from wiki import config
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-the-env-file-0000000")
    assert config.get_settings().key_from == "file"
    assert "wiki.env" in client.get("/settings/claude").text
    client.post("/settings/claude", data={"action": "key", "api_key": KEY})
    assert config.get_settings().anthropic_api_key == KEY
    r = client.post("/settings/claude", data={"action": "remove"})
    assert r.headers["location"] == "/settings/claude?said=removed"
    s = config.get_settings()
    assert s.anthropic_api_key == "sk-ant-from-the-env-file-0000000" and s.key_from == "file"
    assert KEY not in config.claude_file().read_text()


def test_the_cap(client, api, monkeypatch):
    from wiki import config
    monkeypatch.setenv("RECIPE_SPEND_CAP_USD", "10")
    assert 'value="10.00"' in client.get("/settings/claude").text
    r = client.post("/settings/claude", data={"action": "cap", "cap": "25.5"})
    assert r.status_code == 303
    assert config.get_settings().spend_cap_usd == 25.5
    assert "of the $25.50 cap" in client.get("/settings/claude").text
    for bad in ("", "lots", "-1", "1001", "nan", "inf"):
        r = client.post("/settings/claude", data={"action": "cap", "cap": bad})
        assert r.status_code == 422, bad
    assert config.get_settings().spend_cap_usd == 25.5
    # Saving the cap leaves a saved key alone, and the other way round.
    client.post("/settings/claude", data={"action": "key", "api_key": KEY})
    client.post("/settings/claude", data={"action": "cap", "cap": "3"})
    s = config.get_settings()
    assert s.anthropic_api_key == KEY and s.spend_cap_usd == 3.0


def test_a_waiting_import_is_read_once_a_key_is_saved(client, api, con):
    from wiki import jobs
    from wiki.extract import imports
    import_id = imports.create_from_text(con, "Toast\n\n1 slice bread\n\nToast the bread.")
    imports.process(con, jobs.claim(con))                 # no key: it waits
    assert imports.get(con, import_id)["status"] == "waiting"
    assert jobs.claim(con) is None                        # not due for some minutes
    client.post("/settings/claude", data={"action": "key", "api_key": KEY})
    assert jobs.claim(con) is not None                    # due now


def test_the_key_is_not_in_a_backup(client, api, tmp_path):
    import tarfile

    from wiki import backup
    client.post("/settings/claude", data={"action": "key", "api_key": KEY})
    path = backup.write_archive(tmp_path / "all.tar.gz")
    with tarfile.open(path) as tar:
        names = tar.getnames()
        blob = b"".join(tar.extractfile(m).read() for m in tar.getmembers() if m.isfile())
    assert "wiki.db" in names and not any("claude.env" in n for n in names)
    assert KEY.encode() not in blob


def test_needs_a_login(anon, api):
    from wiki import config
    r = anon.post("/settings/claude", data={"action": "key", "api_key": KEY})
    assert r.status_code in (303, 401) and "claude=" not in r.headers.get("location", "")
    assert api["keys"] == [] and not config.claude_file().exists()
