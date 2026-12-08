import http.server
import io
import threading

import pytest
from PIL import Image

from conftest import save
from wiki import fetch


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "blue").save(buf, "PNG")
    return buf.getvalue()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/pic.png":
            body = _png()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/to-private":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.2:{self.server.server_port}/pic.png")
            self.end_headers()
        elif self.path == "/page.html":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<html>not an image</html>")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture()
def web():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture()
def pretend_public(monkeypatch):
    """Lets the test web server on 127.0.0.1 stand in for a public site.
    127.0.0.2 stays private."""
    real = fetch._public
    monkeypatch.setattr(fetch, "_public", lambda ip: ip == "127.0.0.1" or real(ip))


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/x.png", "http://localhost/x.png", "http://192.168.1.1/x.png",
    "http://10.0.0.5:8080/x.png", "http://172.16.3.4/x.png", "http://[::1]/x.png",
    "http://169.254.169.254/latest", "http://[::ffff:192.168.1.1]/x.png",
    "http://100.100.100.100/x.png",  # Tailscale's range
    "http://0.0.0.0/x.png", "http://[fd00::1]/x.png",
])
def test_private_addresses_are_refused(url, web):
    with pytest.raises(fetch.FetchError, match="private network"):
        fetch.fetch_image(url, 1000)


@pytest.mark.parametrize("url", [
    "ftp://example.com/x.png", "file:///etc/passwd", "javascript:alert(1)",
    "https://user:pw@example.com/x.png", "http://exa mple.com/x.png", "notaurl",
])
def test_odd_addresses_are_refused(url):
    with pytest.raises(fetch.FetchError):
        fetch.fetch_image(url, 1000)


def test_download_once_and_link_to_original(client, con, web, pretend_public, tmp_path):
    save(client, "Soup", "x")
    src = web + "/pic.png"
    r = client.post("/p/soup/attachments/fetch", data={"url": src})
    assert f"[![](/media/attachments/1/pic.png)](&lt;{src}&gt;)" in r.text
    att = con.execute("SELECT * FROM attachments").fetchone()
    assert att["source_url"] == src and att["media_type"] == "image/png"
    assert client.get("/media/attachments/1/pic.png").content == _png()
    # On the page: shown from the wiki's copy, linked to the original.
    pid = con.execute("SELECT id FROM pages").fetchone()["id"]
    save(client, "Soup", f"[![](/media/attachments/1/pic.png)](<{src}>)", page_id=pid, base_rev=1)
    html = client.get("/p/soup").text
    assert f'<a href="{src}"><img src="/media/attachments/1/pic.png"' in html


def test_redirect_to_private_address_is_refused(client, con, web, pretend_public):
    save(client, "Soup", "x")
    r = client.post("/p/soup/attachments/fetch", data={"url": web + "/to-private"})
    assert "private network" in r.text
    assert con.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0


def test_not_an_image_and_too_large(client, con, web, pretend_public, monkeypatch):
    save(client, "Soup", "x")
    r = client.post("/p/soup/attachments/fetch", data={"url": web + "/page.html"})
    assert "not an image" in r.text
    assert "answered 404" in client.post("/p/soup/attachments/fetch", data={"url": web + "/no"}).text
    with pytest.raises(fetch.FetchError, match="larger"):
        fetch.fetch_image(web + "/pic.png", 10)
    assert con.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0
