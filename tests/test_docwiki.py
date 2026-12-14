"""The DMS connection, against the fake DMS (HTTPS, test root).

Ask and summaries are never called here."""
import logging
import re

import pytest

from conftest import save


def problem_kind(html: str) -> list[str]:
    return re.findall(r'dwproblem" data-kind="(\w+)"', html)


# ---------------------------------------------------------------- connecting

def test_address_must_be_https_and_bare():
    from wiki.docwiki.connection import normalise_address as n
    assert n("dms.lan") == "https://dms.lan"
    assert n(" https://DMS.lan/ ") == "https://dms.lan"
    assert n("https://192.168.1.50:8443") == "https://192.168.1.50:8443"
    for bad in ("http://dms.lan", "https://dms.lan/api/v1", "https://user:pw@dms.lan", "ftp://dms.lan", "https://"):
        with pytest.raises(ValueError):
            n(bad)


def test_connect_on_the_settings_page(client, docwiki, con, caplog):
    from wiki.docwiki import connection
    caplog.set_level(logging.DEBUG)
    assert "Not connected" in client.get("/settings/wiki").text

    r = client.post("/settings/docwiki/root", data={"address": "http://localhost"})
    assert r.status_code == 400 and "only over https" in r.text

    r = client.post("/settings/docwiki/root", data={"address": docwiki.url})
    assert r.status_code == 303
    page = client.get("/settings/docwiki").text
    assert docwiki.root_sha256 in page and "dms doctor" in page and "dms api-token create wiki" in page
    assert connection.config() is None and not connection.ca_path().exists()     # nothing trusted yet
    assert docwiki.requests == []                                                # and DMS's API not touched

    # Without the confirmation nothing is saved, whatever the token.
    r = client.post("/settings/docwiki/connect", data={"token": docwiki.token, "shown": docwiki.root_sha256})
    assert r.status_code == 400 and connection.config() is None
    # A wrong token: reported as a token problem, nothing saved.
    r = client.post("/settings/docwiki/connect", data={"token": "dwk_wrong", "confirmed": "yes", "shown": docwiki.root_sha256})
    assert r.status_code == 400 and problem_kind(r.text) == ["token"] and connection.config() is None
    assert "dwk_wrong" not in r.text

    r = client.post("/settings/docwiki/connect", data={"token": docwiki.token, "confirmed": "yes", "shown": docwiki.root_sha256})
    assert r.status_code == 303
    page = client.get("/settings/docwiki?connected=1").text
    assert "Connected" in page and "API 1.1.0" in page and docwiki.root_sha256 in page
    assert connection.config().url == docwiki.url
    assert oct(connection.connect_file().stat().st_mode & 0o777) == "0o600"
    assert connection.ca_path().read_text() == docwiki.ca_pem
    assert con.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 2      # the list was read at once

    # The token is in the one file and nowhere a person or a log can see it.
    for path in ("/settings/wiki", "/settings/docwiki", "/docs", "/doc/1", "/search?q=water"):
        assert docwiki.token not in client.get(path).text, path
    assert docwiki.token not in caplog.text
    assert docwiki.token not in repr(connection.config())
    assert docwiki.token not in str(con.execute("SELECT group_concat(value) FROM state").fetchone()[0])


def test_connect_on_the_console(con, docwiki, monkeypatch, capsys):
    from wiki import cli
    from wiki.docwiki import connection
    answers = iter(["no"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": docwiki.token)
    assert cli.main(["connect", docwiki.url]) == 1                  # fingerprint not confirmed
    out = capsys.readouterr()
    assert docwiki.root_sha256 in out.out and "dms doctor" in out.out
    assert "Nothing was trusted or saved" in out.err and connection.config() is None

    answers = iter(["yes"])
    assert cli.main(["connect", docwiki.url]) == 0
    out = capsys.readouterr()
    assert "dms api-token create wiki" in out.out and "Connected to" in out.out and "2 documents read" in out.out
    assert docwiki.token not in out.out + out.err
    assert connection.config().token == docwiki.token

    assert cli.main(["connect", "http://localhost"]) == 2
    assert cli.main(["doctor"]) in (0, 1)
    out = capsys.readouterr().out
    assert "reachable, certificate trusted, token accepted" in out and "storage (NAS): available" in out
    assert "list of documents: 2 known" in out and docwiki.token not in out


def test_works_with_no_docwiki_at_all(client):
    save(client, "Home", "See [[doc:5]] and [[doc:5|the letter]].")
    page = client.get("/p/home").text
    assert 'href="/doc/5">Document 5</a>' in page and ">the letter</a>" in page
    assert "DMS is not connected" in client.get("/search?q=home").text
    assert "Connect it" in client.get("/docs").text
    assert problem_kind(client.get("/doc/5").text) == ["not_connected"]


# ---------------------------------------------------------------- three errors, never merged

def test_token_rejected_stops_the_wiki_asking(client, linked, con):
    from wiki.docwiki import mirror
    linked.token = "dwk_replaced_on_docwiki"            # the owner revoked ours
    r = client.get("/doc/1")
    assert problem_kind(r.text) == ["token"] and "rejected the token" in r.text
    assert len(linked.requests) == 1                    # asked once
    for _ in range(5):                                  # page views, searches and the timer: no more requests
        client.get("/doc/1"); client.get("/search?q=water"); mirror.sync(con)
    assert len(linked.requests) == 1 and linked.bad_tokens == 1
    assert problem_kind(client.get("/search?q=water").text) == ["token"]
    assert mirror.last_sync(con)["kind"] == "token"

    # Connecting again with the new token lifts the stop.
    client.post("/settings/docwiki/root", data={"address": linked.url})
    r = client.post("/settings/docwiki/connect", data={"token": linked.token, "confirmed": "yes", "shown": linked.root_sha256})
    assert r.status_code == 303
    assert problem_kind(client.get("/doc/1").text) == []


def test_certificate_not_trusted_is_its_own_error(client, linked, con):
    from wiki.docwiki import connection
    # 1. the saved root is gone
    connection.ca_path().unlink()
    r = client.get("/doc/1")
    assert problem_kind(r.text) == ["certificate"] and "not trusted" in r.text
    causes = re.findall(r"<li>(.*?)</li>", r.text.split('data-kind="certificate"')[1].split("</ol>")[0], re.S)
    assert len(causes) == 4 and causes[0].startswith("FOUND") and "missing" in causes[0]
    assert "tls.root_sha256" in causes[1] and "tls add-name" in causes[2] and "clock" in causes[3]
    assert linked.requests == []                        # the token was not sent to an untrusted server


def test_root_changed_after_a_rebuild(client, linked, con):
    from wiki.docwiki import mirror
    old = linked.root_sha256
    linked.rebuild()
    assert linked.root_sha256 != old
    r = client.get("/doc/1")
    assert problem_kind(r.text) == ["certificate"]
    page = client.get("/settings/docwiki").text         # Settings looks at DMS's public /ca.crt too
    assert "FOUND: DMS now serves a different root certificate" in page
    assert old in page and linked.root_sha256 in page and "dms doctor" in page
    r = mirror.sync(con)
    assert r["ok"] is False and r["kind"] == "certificate" and any(c.startswith("FOUND") for c in r["causes"])
    assert linked.requests == []
    # The new root is trusted only through the same confirmation as the first time.
    client.post("/settings/docwiki/root", data={"address": linked.url})
    assert client.post("/settings/docwiki/connect", data={"token": linked.token, "confirmed": "yes",
                                                           "shown": linked.root_sha256}).status_code == 303
    assert problem_kind(client.get("/doc/1").text) == []


def test_name_the_certificate_does_not_cover(client, docwiki, con):
    from wiki.docwiki import connection
    client.post("/settings/docwiki/root", data={"address": f"https://127.0.0.2:{docwiki.port}"})
    r = client.post("/settings/docwiki/connect", data={"token": docwiki.token, "confirmed": "yes", "shown": docwiki.root_sha256})
    assert r.status_code == 400 and problem_kind(r.text) == ["certificate"] and "tls add-name" in r.text
    assert connection.config() is None and docwiki.requests == []


def test_unreachable_is_its_own_error(client, linked, con):
    linked.stop_https()
    r = client.get("/doc/1")
    assert problem_kind(r.text) == ["unreachable"] and "cannot be reached" in r.text
    assert "not a certificate or a token problem" in r.text
    assert "Water invoice, March 2024" in r.text        # what the wiki remembers is still shown
    r = client.get("/search?q=water")
    assert problem_kind(r.text) == ["unreachable"] and 'href="/doc/1"' in r.text and "match by title" in r.text
    assert client.get("/doc/1/page/1/image").status_code == 502


def test_429_means_wait(client, linked, con):
    linked.force = 429
    r = client.get("/doc/1")
    assert problem_kind(r.text) == ["later"] and "try again later" in r.text
    n = len(linked.requests)
    client.get("/doc/1"); client.get("/search?q=water")
    assert len(linked.requests) == n                    # waiting, not hammering
    linked.force = None
    con.execute("UPDATE state SET value = replace(value, '\"until\": \"2', '\"until\": \"1') WHERE key = 'docwiki.blocked'")
    con.commit()                                        # the five minutes are over
    assert problem_kind(client.get("/doc/1").text) == []


def test_nas_away_text_and_search_still_work(client, linked):
    linked.nas_ok = False
    r = client.get("/doc/1")
    assert r.status_code == 200 and "87.40 euros" in r.text
    assert "File temporarily unavailable" in r.text and "<img" not in r.text
    assert "Nothing is kept in their place" in r.text
    assert "87.40" in client.get("/search?q=water").text
    r = client.get("/doc/1/page/1/image")
    assert r.status_code == 503 and "temporarily unavailable" in r.text
    assert client.get("/doc/1/original").status_code == 503
    assert "away" in client.get("/settings/docwiki").text
    linked.nas_ok = True
    from wiki.docwiki import connection
    from wiki.db import connect
    c = connect(); connection._clear(c, "docwiki.status"); c.close()
    assert "<img" in client.get("/doc/1").text


# ---------------------------------------------------------------- documents in the wiki

def test_document_page(client, linked):
    save(client, "Bills", "Paid: [[doc:1]]")
    r = client.get("/doc/1")
    assert r.status_code == 200
    assert "Water invoice, March 2024" in r.text and "2024-03-14" in r.text and "Riverside Water Company" in r.text
    # [?] is kept and shown; HTML in a scan's text is text, not markup.
    assert '4<mark class="unread" title="Could not be read">[?]</mark>71' in r.text
    assert "&lt;b&gt;bold&lt;/b&gt;" in r.text and "<b>bold</b>" not in r.text
    assert 'src="/doc/1/page/1/image"' in r.text
    assert f'href="{linked.url}/documents/1"' in r.text         # DMS's own page (links.web)
    assert '<a href="/p/bills">Bills</a>' in r.text             # cited from
    assert "/api/v1" not in r.text and linked.token not in r.text
    assert client.get("/doc/99").status_code == 404

    doc2 = client.get("/doc/2").text
    assert 'class="badge warn">local only</span>' in doc2


def test_files_are_passed_on_by_the_wiki(client, linked, anon):
    r = client.get("/doc/1/page/1/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    assert r.headers["cache-control"] == "no-store"
    r = client.get("/doc/1/original")
    assert r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert client.get("/doc/1/archive").status_code == 200
    assert client.get("/doc/1/page/7/image").status_code == 404
    anon.post("/logout")
    assert anon.get("/doc/1/page/1/image").status_code == 303   # behind the wiki's login


def test_the_wiki_only_reads(client, linked, con):
    from wiki.docwiki import mirror
    save(client, "Bills", "[[doc:1]]")
    for path in ("/doc/1", "/doc/2", "/docs", "/search?q=water", "/docs/pick?q=water", "/doc/1/original",
                 "/settings/docwiki", "/p/bills"):
        client.get(path)
    mirror.sync(con)
    client.post("/settings/docwiki/check")
    assert linked.requests and {m for m, _ in linked.requests} == {"GET"}
    assert not linked.ask_calls and not linked.summary_calls


def test_citations_show_title_and_date(client, linked, con):
    save(client, "Bills", "A [[doc:1]] and B [[doc:1|the March bill]] and C [[doc:2]] and D [[doc:77]].")
    page = client.get("/p/bills").text
    assert '<a class="wikilink doclink" href="/doc/1">Water invoice, March 2024 (2024-03-14)</a>' in page
    assert '<a class="wikilink doclink" href="/doc/1">the March bill</a>' in page
    assert 'class="wikilink doclink localonly" href="/doc/2">Letter from the doctor (2023-11-02)</a>' in page
    assert 'class="wikilink doclink unknown" href="/doc/77">Document 77</a>' in page
    # Recipes can cite documents too.
    assert "doc:1" in con.execute("SELECT group_concat(target_kind || ':' || target_key) FROM links").fetchone()[0]


def test_mirror_first_everything_then_only_what_changed(client, linked, con):
    from wiki.docwiki import mirror
    for n in range(3, 253):                             # more than two pages of a hundred
        linked.add(n, f"Paper {n}", ["text"], updated_at="2024-02-01T00:00:00Z")
    con.execute("DELETE FROM state WHERE key = 'docwiki.sync'"); con.execute("DELETE FROM documents"); con.commit()
    r = mirror.sync(con)
    assert r["ok"] and r["full"] and r["changed"] == 252 and mirror.count(con) == 252
    lists = [p for m, p in linked.requests if "/documents?" in p]
    assert len(lists) == 3 and all("updated_since" not in p for p in lists)
    assert [("offset=0" in p, "offset=100" in p, "offset=200" in p) for p in lists] == \
        [(True, False, False), (False, True, False), (False, False, True)]

    linked.requests.clear()
    linked.docs[1].update(title="Water invoice, corrected", updated_at="2999-01-01T00:00:00Z")
    linked.add(300, "Brand new", ["x"], updated_at="2999-01-01T00:00:00Z")
    r = mirror.sync(con)
    assert r["ok"] and not r["full"] and r["changed"] == 2
    (path,) = [p for m, p in linked.requests if "/documents?" in p]
    assert "updated_since=20" in path                   # the time of the poll before, a little earlier
    assert mirror.get(con, 1)["title"] == "Water invoice, corrected" and mirror.get(con, 300)
    assert mirror.count(con) == 253                     # nothing is ever deleted

    del linked.docs[2]
    mirror.sync(con)
    assert mirror.get(con, 2)["local_only"] is True
    assert "corrected" in client.get("/docs").text and "local only" in client.get("/docs").text
    assert "Paper 7" not in client.get("/docs?tag=health").text


def test_sync_command(con, linked, capsys):
    from wiki import cli
    assert cli.main(["sync"]) == 0
    assert "ok:" in capsys.readouterr().out
    linked.token = "changed"
    assert cli.main(["sync"]) == 1
    assert "rejected the token" in capsys.readouterr().out


def test_sync_command_without_docwiki(con, capsys):
    from wiki import cli
    assert cli.main(["sync"]) == 0
    assert "not connected" in capsys.readouterr().out


# ---------------------------------------------------------------- one search box

def test_search_has_three_labelled_groups(client, linked):
    save(client, "Garden", "The water butt holds 200 litres.")
    client.post("/recipes/save", data={
        "title": "Barley water", "group_name": "", "ing_group": "0", "ing_qty": "1", "ing_unit": "cup",
        "ing_item": "barley", "ing_note": "", "ing_scales": "1", "steps": "Boil."})
    page = client.get("/search?q=water").text
    groups = re.findall(r'<h2 id="g-(\w+)">', page)
    assert groups == ["pages", "recipes", "docs"]
    pages, recipes, docs = re.split(r'<h2 id="g-\w+">', page)[1:]
    assert 'href="/p/garden"' in pages and 'href="/r/barley-water"' in recipes
    assert 'href="/doc/1"' in docs and "<mark>water</mark> charge is 87.40 euros" in docs
    # Found in the text, which only DMS holds; and what it sends back is escaped again here.
    docs = client.get("/search?q=reference").text.split('id="g-docs"')[1]
    assert "4[?]71" in docs and "&lt;b&gt;bold&lt;/b&gt;" in docs and "<b>" not in docs
    assert "No document matches" in client.get("/search?q=zebra").text
    assert 'class="badge warn"' in client.get("/search?q=blood").text


def test_insert_document_picker(client, linked):
    assert 'hx-get="/docs/pick"' in client.get("/new").text
    r = client.get("/docs/pick?q=water")
    assert 'data-insert="[[doc:1]]"' in r.text and "Water invoice, March 2024" in r.text
    assert "<html" not in r.text                        # a fragment for the editor
    assert client.get("/docs/pick?q=").text.strip() == ""


def test_snippets_are_not_trusted():
    from wiki.docwiki.documents import safe_snippet, mark_unread
    assert str(safe_snippet("a <mark>b</mark> <script>x</script> &amp; &lt;i&gt;")) == \
        "a <mark>b</mark> &lt;script&gt;x&lt;/script&gt; &amp; &lt;i&gt;"
    assert str(mark_unread("1[?]0 <img>")) == '1<mark class="unread" title="Could not be read">[?]</mark>0 &lt;img&gt;'


def test_backup_never_holds_the_connection(client, linked, tmp_path, monkeypatch):
    import tarfile
    from wiki import backup
    out = backup.write_archive(tmp_path / "bk.tar.gz")       # what goes to the NFS export
    with tarfile.open(out) as tar:
        names = tar.getnames()
        blob = b"".join(tar.extractfile(m).read() for m in tar.getmembers() if m.isfile())
    assert not any("connect" in n or n.endswith(".crt") for n in names)
    assert linked.token.encode() not in blob


def test_the_skill_names_and_the_old_ones_both_work(con, monkeypatch, tmp_path):
    """DMS_URL / DMS_TOKEN / DMS_CA, as the dms-api skill names them; a
    container set up when DMS was called DocWiki keeps its DOCWIKI_* lines."""
    from wiki.docwiki import connection
    connection.conn_dir().mkdir(parents=True, exist_ok=True)
    connection.connect_file().write_text("DOCWIKI_URL=https://old.lan\nDOCWIKI_TOKEN=dwk_old\n")
    assert connection.config().url == "https://old.lan"
    connection.connect_file().write_text("DMS_URL=https://dms.lan/\nDMS_TOKEN=dwk_new\n")
    cfg = connection.config()
    assert cfg.url == "https://dms.lan" and cfg.token == "dwk_new"
    monkeypatch.setenv("DOCWIKI_CA", str(tmp_path / "old.crt"))
    assert connection.ca_path() == tmp_path / "old.crt"
    monkeypatch.setenv("DMS_CA", str(tmp_path / "new.crt"))
    assert connection.ca_path() == tmp_path / "new.crt"
