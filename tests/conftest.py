import pytest
from fastapi.testclient import TestClient

PASSWORD = "correct horse battery"
ORIGIN = {"origin": "https://testserver"}


@pytest.fixture()
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("WIKI_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("WIKI_DEV", raising=False)
    # DMS: nothing connected, and its folder inside the test's own.
    monkeypatch.setenv("WIKI_DOCWIKI_DIR", str(tmp_path / "docwiki-connection"))
    monkeypatch.setenv("WIKI_KEYS_DIR", str(tmp_path / "keys"))
    monkeypatch.setenv("WIKI_ADMIN_PASSWORD_FILE", str(tmp_path / "admin-password"))
    for name in ("DMS_URL", "DMS_TOKEN", "DMS_CA", "DOCWIKI_URL", "DOCWIKI_TOKEN", "DOCWIKI_CA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,127.0.0.2")   # the fake DMS is on this machine
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,127.0.0.2")
    from wiki import auth, db
    c = db.connect()
    db.migrate(c)
    auth.set_password(c, PASSWORD, must_change=False)
    yield c
    c.close()


@pytest.fixture()
def anon(con):
    """A browser that has not logged in."""
    from wiki.main import create_app
    with TestClient(create_app(), base_url="https://testserver", headers=ORIGIN,
                    follow_redirects=False) as c:
        yield c


@pytest.fixture()
def client(anon):
    r = anon.post("/login", data={"password": PASSWORD})
    assert r.status_code == 303
    return anon


def save(client, title, body="", tags="", page_id="", base_rev=0, comment=""):
    return client.post("/save", data={"title": title, "body": body, "tags": tags,
                                      "page_id": page_id, "base_rev": base_rev,
                                      "comment": comment})


@pytest.fixture()
def docwiki(tmp_path, monkeypatch):
    """A fake DMS over HTTPS with its own test root. Not connected yet."""
    from fake_docwiki import FakeDocWiki
    from wiki.docwiki import connection
    fake = FakeDocWiki(tmp_path / "fake-docwiki")
    monkeypatch.setattr(connection, "CA_PORT", fake.http_port)
    fake.add(1, "Water invoice, March 2024", ["The water charge is 87.40 euros.\nReference 4[?]71 <b>bold</b>"],
             tags=["housing", "utilities"])
    fake.add(2, "Letter from the doctor", ["Blood results are fine."], date="2023-11-02",
             tags=["health"], local_only=True, correspondent="Dr Adler", updated_at="2024-01-01T09:00:00Z")
    yield fake
    fake.stop()


@pytest.fixture()
def linked(con, docwiki):
    """The wiki connected to the fake DMS, as `wiki connect` leaves it."""
    from wiki.docwiki import connection
    from wiki.docwiki import mirror
    connection.connect(con, docwiki.url, docwiki.ca_pem, docwiki.token)
    assert mirror.sync(con)["ok"]
    connection._clear(con, "docwiki.status")        # each test asks for a fresh status
    docwiki.requests.clear()
    return docwiki
