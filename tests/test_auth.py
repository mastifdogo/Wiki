from conftest import PASSWORD


def test_everything_needs_login(anon):
    for path in ("/", "/pages", "/p/home", "/search?q=x", "/new", "/wanted", "/tags",
                 "/media/attachments/1/x.png", "/account/password"):
        r = anon.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/login"), path
    assert anon.post("/save", data={"title": "x"}).status_code == 401
    assert anon.post("/preview", data={"body": "x"}).status_code == 401
    assert anon.get("/healthz").status_code == 200
    assert anon.get("/static/app.css").status_code == 200


def test_wrong_password_then_lockout(anon):
    for _ in range(5):
        assert anon.post("/login", data={"password": "nope"}).status_code == 401
    assert anon.post("/login", data={"password": PASSWORD}).status_code == 429


def test_cookie_flags(anon):
    r = anon.post("/login", data={"password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert "max-age" not in cookie
    r = anon.post("/login", data={"password": PASSWORD, "trusted": "1"})
    assert f"max-age={180 * 86400}" in r.headers["set-cookie"].lower()


def test_login_next_cannot_leave_the_site(anon):
    r = anon.post("/login", data={"password": PASSWORD, "next": "//evil.example/"})
    assert r.headers["location"] == "/"


def test_forced_password_change(anon, con):
    from wiki import auth
    auth.set_password(con, "first-boot-password", must_change=True)
    anon.post("/login", data={"password": "first-boot-password"})
    assert anon.get("/pages").headers["location"] == "/account/password"
    assert anon.post("/save", data={"title": "x"}).headers["location"] == "/account/password"
    r = anon.post("/account/password", data={"current": "first-boot-password",
                                             "new": "abc", "again": "abc"})
    assert r.status_code == 400
    r = anon.post("/account/password", data={"current": "first-boot-password",
                                             "new": "a much longer one", "again": "a much longer one"})
    assert r.status_code == 303
    assert anon.get("/pages").status_code == 200


def test_posts_from_another_site_are_refused(client):
    r = client.post("/save", data={"title": "x"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.get("/p/x").status_code == 404


def test_logout(client):
    assert client.post("/logout").status_code == 303
    assert client.get("/pages").status_code == 303


def test_security_headers(client):
    r = client.get("/pages")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_a_four_digit_password_is_enough(client, anon):
    r = client.post("/account/password", data={"current": PASSWORD, "new": "4821", "again": "4821"})
    assert r.status_code == 303
    client.post("/logout")
    assert anon.post("/login", data={"password": "4821"}).status_code == 303
