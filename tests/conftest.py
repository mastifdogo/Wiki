import pytest
from fastapi.testclient import TestClient

PASSWORD = "correct horse battery"
ORIGIN = {"origin": "https://testserver"}


@pytest.fixture()
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("WIKI_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("WIKI_DEV", raising=False)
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
