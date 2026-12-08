import io

from PIL import Image

from conftest import save


def test_create_view_and_revisions(client, con):
    assert save(client, "Home", "first", tags="A, b").headers["location"] == "/p/home"
    page = con.execute("SELECT * FROM pages").fetchone()
    save(client, "Home", "second", page_id=page["id"], base_rev=1, comment="reworded")
    # Saving without a change adds no revision.
    save(client, "Home", "second", page_id=page["id"], base_rev=2)
    revs = con.execute("SELECT rev_no, body, comment FROM page_revisions ORDER BY rev_no").fetchall()
    assert [(r["rev_no"], r["body"]) for r in revs] == [(1, "first"), (2, "second")]
    r = client.get("/p/home/history")
    assert "reworded" in r.text
    assert client.get("/").headers["location"] == "/p/home"


def test_diff_and_restore(client, con):
    save(client, "Soup", "line one\nline two", tags="old")
    pid = con.execute("SELECT id FROM pages").fetchone()["id"]
    save(client, "Soup", "line one\nline 2", tags="new", page_id=pid, base_rev=1)
    r = client.get("/p/soup/diff?a=1&b=2")
    assert "line two" in r.text and "line 2" in r.text and 'class="del"' in r.text
    assert client.post("/p/soup/restore/1").status_code == 303
    page = con.execute("SELECT * FROM pages").fetchone()
    assert page["body"] == "line one\nline two" and page["rev_no"] == 3
    assert [r["tag"] for r in con.execute("SELECT tag FROM page_tags")] == ["old"]
    # The restore is itself a revision; the one it replaced is still there.
    assert con.execute("SELECT COUNT(*) FROM page_revisions").fetchone()[0] == 3
    assert "Restored revision 1" in client.get("/p/soup/history").text


def test_links_backlinks_and_wanted(client):
    save(client, "Soup", "x")
    save(client, "Home", "See [[Soup]], [[soup|the soup]] and [[Bread Rolls]].\n\n`[[Not A Link]]`")
    html = client.get("/p/home").text
    assert '<a class="wikilink" href="/p/soup">Soup</a>' in html
    assert '<a class="wikilink" href="/p/soup">the soup</a>' in html
    assert '<a class="wikilink wanted" href="/new?title=Bread%20Rolls">Bread Rolls</a>' in html
    assert "<code>[[Not A Link]]</code>" in html
    soup = client.get("/p/soup").text
    assert 'Pages that link here' in soup and '<a href="/p/home">Home</a>' in soup
    wanted = client.get("/wanted").text
    assert "Bread Rolls" in wanted and "Not A Link" not in wanted
    save(client, "Bread rolls", "now written")
    assert "Bread Rolls" not in client.get("/wanted").text


def test_rename_leaves_a_redirect_and_keeps_backlinks(client, con):
    save(client, "Soup", "x")
    save(client, "Home", "[[Soup]]")
    pid = con.execute("SELECT id FROM pages WHERE slug='soup'").fetchone()["id"]
    assert save(client, "Tomato Soup", "x", page_id=pid, base_rev=1).headers["location"] == "/p/tomato-soup"
    r = client.get("/p/soup")
    assert r.status_code == 303 and r.headers["location"] == "/p/tomato-soup?from=soup"
    assert "Redirected from" in client.get(r.headers["location"]).text
    # The old link still resolves, is not "wanted", and still counts as a backlink.
    assert 'href="/p/tomato-soup">Soup</a>' in client.get("/p/home").text
    assert "Soup" not in client.get("/wanted").text
    assert '<a href="/p/home">Home</a>' in client.get("/p/tomato-soup").text
    # Renaming back removes the redirect that would now point at itself.
    save(client, "Soup", "x", page_id=pid, base_rev=2)
    assert client.get("/p/soup").status_code == 200
    assert client.get("/p/tomato-soup").headers["location"].startswith("/p/soup")


def test_rename_onto_existing_page_is_refused(client, con):
    save(client, "A", "a")
    save(client, "B", "b")
    pid = con.execute("SELECT id FROM pages WHERE slug='a'").fetchone()["id"]
    r = save(client, "B", "a", page_id=pid, base_rev=1)
    assert r.status_code == 400 and "already exists" in r.text
    assert save(client, "b", "again").status_code == 400


def test_edit_conflict_keeps_both(client, con):
    save(client, "Soup", "one")
    pid = con.execute("SELECT id FROM pages").fetchone()["id"]
    save(client, "Soup", "two", page_id=pid, base_rev=1)
    r = save(client, "Soup", "mine", page_id=pid, base_rev=1)
    assert r.status_code == 409 and "mine" in r.text and 'name="base_rev" value="2"' in r.text
    assert con.execute("SELECT body FROM pages").fetchone()["body"] == "two"


def test_raw_html_is_not_rendered(client):
    body = ('<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n'
            'inline <b>bold</b> [x](javascript:alert(1))')
    save(client, "Bad", body)
    html = client.get("/p/bad").text
    assert "<script>alert" not in html and "<img src=x" not in html and "<b>bold" not in html
    assert "&lt;script&gt;" in html
    assert 'href="javascript:' not in html
    assert "<script>alert" not in client.post("/preview", data={"body": body}).text


def test_unreadable_mark_is_kept(client):
    save(client, "Scan", "Total: 8[?].40 euros, ref [?]")
    html = client.get("/p/scan").text
    assert "8[?].40 euros, ref [?]" in html


def test_title_is_escaped(client):
    save(client, "<i>x</i> & y", "t")
    html = client.get("/p/i-x-i-y").text
    assert "&lt;i&gt;x&lt;/i&gt; &amp; y" in html and "<i>x</i>" not in html


def test_search(client):
    save(client, "Tomato soup", "Simmer the tomatoes with basil.", tags="dinner")
    save(client, "Bread", "Flour, water, salt.")
    r = client.get("/search?q=tomat")
    assert "Wiki pages" in r.text and "/p/tomato-soup" in r.text and "/p/bread" not in r.text
    assert "<mark>tomatoes</mark>" in client.get("/search?q=tomatoes").text
    assert "/p/tomato-soup" in client.get("/search?q=dinner").text
    # Every word must match.
    assert "/p/tomato-soup" not in client.get("/search?q=tomato+flour").text
    # Search syntax typed by the user is treated as words.
    for q in ('"', 'AND OR NOT', 'title:x*', '(', "a' OR 1=1"):
        assert client.get("/search", params={"q": q}).status_code == 200
    # A saved change is searchable at once; the old text is not.
    assert "No page matches" in client.get("/search?q=zzzz").text


def test_search_follows_edits(client, con):
    save(client, "Soup", "parsnip")
    pid = con.execute("SELECT id FROM pages").fetchone()["id"]
    save(client, "Soup", "carrot", page_id=pid, base_rev=1)
    assert "/p/soup" in client.get("/search?q=carrot").text
    assert "/p/soup" not in client.get("/search?q=parsnip").text


def test_tags(client):
    save(client, "Soup", "x", tags="Dinner, #quick, dinner")
    assert 'href="/tag/dinner"' in client.get("/p/soup").text
    assert "quick" in client.get("/tags").text
    assert "/p/soup" in client.get("/tag/dinner").text


def test_missing_page_offers_to_create(client):
    r = client.get("/p/no-such")
    assert r.status_code == 404 and "/new?title=" in r.text


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    return buf.getvalue()


def test_attachments(client, con, tmp_path):
    save(client, "Soup", "x")
    r = client.post("/p/soup/attachments", files={"file": ("../My Photo!.png", _png(), "image/png")})
    assert r.status_code == 200 and "/media/attachments/1/My-Photo.png" in r.text
    r = client.get("/media/attachments/1/My-Photo.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert len(list((tmp_path / "media" / "attachments").iterdir())) == 1
    # Not an image, whatever it claims to be.
    r = client.post("/p/soup/attachments",
                    files={"file": ("x.png", b"<svg onload=alert(1)>", "image/png")})
    assert "not an image" in r.text
    assert con.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 1
    assert client.post("/attachments/1/delete").status_code == 200
    assert list((tmp_path / "media" / "attachments").iterdir()) == []
    assert client.get("/media/attachments/1/My-Photo.png").status_code == 404


def test_delete_page(client, con, tmp_path):
    save(client, "Soup", "parsnip", tags="dinner")
    save(client, "Home", "[[Soup]]")
    pid = con.execute("SELECT id FROM pages WHERE slug='soup'").fetchone()["id"]
    save(client, "Tomato Soup", "parsnip [[Home]]", page_id=pid, base_rev=1)
    client.post("/p/tomato-soup/attachments", files={"file": ("a.png", _png(), "image/png")})
    r = client.get("/p/tomato-soup/delete")
    assert r.status_code == 200 and "all 2 revisions" in r.text and "1 attached image" in r.text
    assert con.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 2  # GET deletes nothing
    assert client.post("/p/tomato-soup/delete").headers["location"] == "/pages"
    assert client.get("/p/tomato-soup").status_code == 404
    assert client.get("/p/soup").status_code == 404  # the redirect went with it
    for table in ("page_revisions", "page_tags", "redirects", "attachments"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE page_id = ?", (pid,)).fetchone()[0] == 0
    assert list((tmp_path / "media" / "attachments").iterdir()) == []
    assert "/p/tomato-soup" not in client.get("/search?q=parsnip").text
    # The link on Home is now a wanted page, and Home has lost its backlink.
    assert "Soup" in client.get("/wanted").text
    assert "None yet" in client.get("/p/home").text
    # The name is free again.
    assert save(client, "Soup", "new").status_code == 303
