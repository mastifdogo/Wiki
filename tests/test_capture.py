"""The capture app's pages and the answers its scripts depend on."""
import json
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "wiki" / "static" / "capture"


def test_capture_needs_the_wiki_login(anon):
    r = anon.get("/capture", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/capture"
    page = anon.get("/login?next=/capture").text
    assert 'name="trusted" value="1" checked' in page          # a phone stays signed in
    assert 'name="trusted" value="1" checked' not in anon.get("/login").text


def test_capture_page_uses_the_camera_input(client):
    r = client.get("/capture")
    assert r.status_code == 200
    assert '<input id="camera" type="file" accept="image/*" capture="environment">' in r.text
    assert 'rel="manifest" href="/static/capture/manifest.webmanifest"' in r.text
    assert "Anthropic" in r.text                                # says what leaves the phone
    assert "<script>" not in r.text                             # nothing inline: the CSP forbids it


def test_service_worker_may_look_after_capture(client):
    r = client.get("/capture/sw.js")
    assert r.status_code == 200
    assert r.headers["service-worker-allowed"] == "/capture"
    assert "javascript" in r.headers["content-type"]
    # Every file it keeps for offline use exists.
    listed = [line.strip().strip('",') for line in r.text.split("const SHELL = [")[1].split("];")[0].splitlines() if line.strip()]
    assert "/capture" in listed
    for path in listed:
        assert client.get(path).status_code == 200, path


def test_manifest_and_icons(anon):
    r = anon.get("/static/capture/manifest.webmanifest")      # fetched without the login cookie
    assert r.status_code == 200
    m = json.loads(r.text)
    assert m["start_url"] == "/capture" and m["scope"] == "/capture" and m["display"] == "standalone"
    assert any(i.get("purpose") == "maskable" for i in m["icons"])
    for icon in m["icons"]:
        assert anon.get(icon["src"]).headers["content-type"] == "image/png"


def test_scripts_get_401_not_the_login_page(anon):
    r = anon.get("/recipes/import/1/status", headers={"Accept": "application/json"}, follow_redirects=False)
    assert r.status_code == 401
    r = anon.post("/recipes/import/photos", headers={"Accept": "application/json", "Origin": "http://testserver"},
                  files={"files": ("a.jpg", b"x", "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 401
