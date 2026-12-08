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


def _recipe(client, title="Flat bread", extra=""):
    r = client.post("/recipes/save", data={
        "title": title, "tags": "bread", "yield_amount": "4", "yield_label": "breads",
        "group_name": [""], "ing_group": ["0"], "ing_qty": ["1 1/2"], "ing_unit": ["cups"],
        "ing_item": ["flour"], "ing_note": [""], "ing_scales": ["0"],
        "steps": "Mix.\n\nBake 1[?] minutes." + extra}, follow_redirects=False)
    assert r.status_code == 303, r.text[:300]


def test_recipes_for_the_phone(client):
    _recipe(client)
    data = client.get("/capture/recipes.json").json()
    assert [r["title"] for r in data["recipes"]] == ["Flat bread"]
    one = data["recipes"][0]
    assert "flour" in one["words"] and "bread" in one["words"]
    assert 'class="qty"' in one["html"] and "1[?] minutes" in one["html"]
    assert "<script" not in one["html"]
    # Nothing is sent again while the phone's copy is current; a change sends it all.
    assert client.get("/capture/recipes.json?have=" + data["stamp"]).json() == {"stamp": data["stamp"], "unchanged": True}
    _recipe(client, "Soup")
    again = client.get("/capture/recipes.json?have=" + data["stamp"]).json()
    assert len(again["recipes"]) == 2 and again["stamp"] != data["stamp"]


def test_recipes_for_the_phone_need_the_login(anon):
    assert anon.get("/capture/recipes.json", headers={"Accept": "application/json"}).status_code == 401
    assert anon.get("/capture/update.json", headers={"Accept": "application/json"}).status_code == 401


def test_update_asked_from_the_phone(client, tmp_path, monkeypatch):
    post = lambda: client.post("/updates/check", headers={"Accept": "application/json", "Origin": "http://testserver"})
    monkeypatch.setenv("WIKI_UPDATE_CONFIG", str(tmp_path / "missing"))
    assert post().json() == {"asked": False}                   # no updater on this machine
    monkeypatch.setenv("WIKI_UPDATE_CONFIG", str(tmp_path))
    assert post().json() == {"asked": True}
    assert (tmp_path / "run-now").exists()
    info = client.get("/capture/update.json").json()
    assert info["pending"] is True and info["available"] is True and info["installed"]
