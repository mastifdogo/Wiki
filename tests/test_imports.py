"""Recipe import, with the Claude API replaced by a fake."""
import io
import json
import logging

import pytest
from PIL import Image

from wiki import jobs, worker
from wiki.extract import claude, imports

KEY = "sk-ant-test-SECRETSECRET"

GOOD = {
    "title": "Oat biscuits", "description": "", "yield_amount": {"n": 24, "d": 1},
    "yield_label": "biscuits", "prep_minutes": None, "cook_minutes": 12,
    "groups": [{"name": "", "ingredients": [
        {"quantity": {"min": {"n": 1, "d": 2}, "max": None}, "unit": "cup", "item": "butter",
         "note": "", "scales": True},
        {"quantity": None, "unit": "", "item": "salt", "note": "to taste", "scales": True},
        {"quantity": {"min": {"n": 1, "d": 1}, "max": None}, "unit": "tsp",
         "item": "bak[?]g soda", "note": "", "scales": True}]}],
    "steps": ["Cream the {{1/2 cup|butter}}.", "Bake at 180 C for 1[?] minutes."],
    "notes": "", "source": "", "tags": [],
}


def jpeg(size=(40, 30), exif_orientation=None, color=(200, 30, 30)) -> bytes:
    im = Image.new("RGB", size, color)
    out = io.BytesIO()
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        im.save(out, "JPEG", exif=exif)
    else:
        im.save(out, "JPEG")
    return out.getvalue()


class Fake:
    """Stands in for claude.read_recipe; records what it was given."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, client, model, photos, text):
        self.calls.append({"photos": photos, "text": text, "model": model})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, claude.Reply):
            return answer
        body = answer if isinstance(answer, str) else json.dumps(answer)
        return claude.Reply(text=body, model=model, input_tokens=4000, output_tokens=600,
                            stop_reason="end_turn")


@pytest.fixture()
def fake(monkeypatch):
    def install(*answers, key=KEY):
        if key:
            monkeypatch.setenv("ANTHROPIC_API_KEY", key)
        else:
            monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        f = Fake(*answers)
        monkeypatch.setattr(claude, "read_recipe", f)
        monkeypatch.setattr(claude, "make_client", lambda api_key: object())
        return f
    return install


def upload(client, *photos, key=None, json_reply=False):
    files = [("files", (f"p{n}.jpg", data, "image/jpeg")) for n, data in enumerate(photos)]
    return client.post("/recipes/import/photos", files=files,
                       data={"client_key": key} if key else {},
                       headers={"accept": "application/json"} if json_reply else {})


def run(con):
    while worker.run_once(con):
        pass


def status(con, import_id=1):
    return imports.get(con, import_id)["status"]


def test_several_photos_make_one_recipe(client, con, fake):
    f = fake(GOOD)
    r = upload(client, jpeg(), jpeg(color=(0, 0, 200)), jpeg())
    assert r.status_code == 303 and r.headers["location"] == "/recipes/import/1"
    assert "Reading your recipe" in client.get("/recipes/import/1").text
    run(con)
    assert len(f.calls) == 1 and len(f.calls[0]["photos"]) == 3 and f.calls[0]["text"] == ""
    assert con.execute("SELECT COUNT(*) FROM recipe_imports").fetchone()[0] == 1
    assert status(con) == "ready"
    page = client.get("/recipes/import/1").text
    assert "Read by Claude, unchecked" in page and 'value="Oat biscuits"' in page
    assert page.count('<img src="/media/recipe-photos/') == 3
    assert client.get("/media/recipe-photos/1").headers["content-type"] == "image/jpeg"


def test_draft_is_not_published_until_accepted(client, con, fake):
    fake(GOOD)
    upload(client, jpeg())
    run(con)
    assert con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0
    assert "Oat biscuits" not in client.get("/recipes").text
    assert "Oat biscuits" not in client.get("/search?q=biscuits").text
    assert client.get("/r/oat-biscuits").status_code == 404
    assert "Oat biscuits" in client.get("/recipes/imports").text
    form = {"title": "Oat biscuits", "yield_amount": "24", "yield_label": "biscuits",
            "group_name": "", "ing_group": ["0", "0"], "ing_qty": ["1/2", ""],
            "ing_unit": ["cup", ""], "ing_item": ["butter", "salt"], "ing_note": ["", ""],
            "ing_scales": ["1", "1"], "steps": "Cream the butter."}
    r = client.post("/recipes/import/1/save", data={**form, "action": "draft"})
    assert r.status_code == 200 and "Draft saved" in r.text
    assert con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0
    r = client.post("/recipes/import/1/save", data={**form, "action": "accept"})
    assert r.status_code == 303 and r.headers["location"] == "/r/oat-biscuits"
    page = client.get("/r/oat-biscuits").text
    assert "The original" in page and "/media/recipe-photos/1" in page and "recipe-v1" in page
    assert "Oat biscuits" in client.get("/recipes").text
    assert status(con) == "accepted"
    assert client.get("/recipes/import/1").headers["location"] == "/r/oat-biscuits"


def test_unreadable_parts_and_empty_amounts_are_flagged(client, con, fake):
    fake(GOOD)
    upload(client, jpeg())
    run(con)
    page = client.get("/recipes/import/1").text
    assert "3 things to check" in page
    assert "“salt” has no amount" in page and "“bak[?]g soda”" in page and "Step 2" in page
    assert 'value="bak[?]g soda" class="check"' in page       # [?] kept as written
    assert 'name="ing_qty" value="" class="check"' in page
    assert 'name="ing_qty" value="1/2" inputmode' in page      # a read amount is not flagged


def test_invalid_answer_is_retried_once_then_failed_and_photos_kept(client, con, fake):
    f = fake('{"title": "x", "steps": "not a list"}')
    upload(client, jpeg())
    run(con)
    assert len(f.calls) == 2
    imp = imports.get(con, 1)
    assert imp["status"] == "failed" and "not a valid recipe" in imp["error"]
    assert imports.photo_path(imports.photos(con, 1)[0]).is_file()
    page = client.get("/recipes/import/1").text
    assert "could not be read" in page and "Try reading again" in page
    assert "/media/recipe-photos/1" in page and "Type it in by hand" in page
    assert con.execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0] == 2   # both paid for
    # typing it in by hand still makes a recipe, with the photos
    r = client.post("/recipes/import/1/save", data={
        "title": "By hand", "group_name": "", "steps": "Mix.", "action": "accept"})
    assert r.headers["location"] == "/r/by-hand"
    assert "Typed in by hand from the original" in client.get("/r/by-hand").text


def test_invalid_then_valid_answer_succeeds(client, con, fake):
    f = fake("not json at all", GOOD)
    upload(client, jpeg())
    run(con)
    assert len(f.calls) == 2 and status(con) == "ready"


def test_try_again_after_failure(client, con, fake):
    f = fake("nope", "nope", GOOD)
    upload(client, jpeg())
    run(con)
    assert status(con) == "failed"
    assert client.post("/recipes/import/1/retry").status_code == 303
    run(con)
    assert status(con) == "ready" and len(f.calls) == 3


def test_not_a_recipe_fails(client, con, fake):
    fake({**GOOD, "title": "", "notes": "This is a photo of a cat."})
    upload(client, jpeg())
    run(con)
    imp = imports.get(con, 1)
    assert imp["status"] == "failed" and "no recipe was found" in imp["error"]


def test_no_api_key_waits_and_says_so(client, con, fake):
    f = fake(GOOD, key="")
    assert "No API key is set" in client.get("/recipes/import").text
    upload(client, jpeg())
    run(con)
    assert f.calls == [] and status(con) == "waiting"
    assert "No API key is set" in client.get("/recipes/import/1").text
    assert imports.photo_path(imports.photos(con, 1)[0]).is_file()
    # manual entry still works
    assert client.get("/recipes/new").status_code == 200


def test_waiting_import_is_read_once_the_key_is_set(client, con, fake, monkeypatch):
    fake(GOOD, key="")
    upload(client, jpeg())
    run(con)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    jobs.wake(con, imports.JOB, 1)
    run(con)
    assert status(con) == "ready"


def test_spend_cap_reached(client, con, fake, monkeypatch):
    f = fake(GOOD)
    monkeypatch.setenv("RECIPE_SPEND_CAP_USD", "0.01")
    upload(client, jpeg())
    run(con)                         # 4000 in + 600 out = $0.014: over the cap now
    assert status(con, 1) == "ready"
    upload(client, jpeg())
    run(con)
    assert len(f.calls) == 1 and status(con, 2) == "waiting"
    assert "spend cap is reached" in client.get("/recipes/import/2").text
    assert "spend cap is reached" in client.get("/recipes/import").text
    assert client.get("/recipes/new").status_code == 200


def test_cost_uses_configured_prices(con, monkeypatch):
    from wiki.config import get_settings
    assert imports.cost(get_settings(), 1_000_000, 1_000_000) == pytest.approx(12.0)
    monkeypatch.setenv("RECIPE_PRICE_INPUT_PER_MTOK", "3")
    assert imports.cost(get_settings(), 1_000_000, 0) == pytest.approx(3.0)


def test_exif_rotation_is_applied():
    data, w, h = imports.normalise_photo(jpeg((40, 30), exif_orientation=6))
    assert (w, h) == (30, 40)
    with Image.open(io.BytesIO(data)) as im:
        assert im.size == (30, 40) and not im.getexif().get(0x0112)


def test_big_photos_are_shrunk():
    _, w, h = imports.normalise_photo(jpeg((4000, 1000)))
    assert (w, h) == (2000, 500)


def test_not_a_photo_is_refused(client, con, fake):
    fake(GOOD)
    r = client.post("/recipes/import/photos",
                    files=[("files", ("x.jpg", b"hello", "image/jpeg"))])
    assert r.status_code == 400 and "not a photo" in r.text
    assert con.execute("SELECT COUNT(*) FROM recipe_imports").fetchone()[0] == 0


def test_pdf_pages_become_photos(client, con, fake):
    import shutil
    if not shutil.which("pdftoppm"):
        pytest.skip("pdftoppm is not installed")
    f = fake(GOOD)
    pages = [Image.new("RGB", (300, 400), c) for c in ("white", "gray")]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    r = client.post("/recipes/import/photos",
                    files=[("files", ("r.pdf", out.getvalue(), "application/pdf"))])
    assert r.status_code == 303
    run(con)
    assert len(f.calls[0]["photos"]) == 2
    assert len(imports.photos(con, 1, "original")) == 1
    assert "Download the PDF as uploaded" in client.get("/recipes/import/1").text


def test_pasted_text_import(client, con, fake):
    f = fake(GOOD)
    r = client.post("/recipes/import/text", data={"text": "Oat biscuits\n1/2 cup butter"})
    assert r.status_code == 303
    run(con)
    assert f.calls[0]["photos"] == [] and "1/2 cup butter" in f.calls[0]["text"]
    assert "1/2 cup butter" in client.get("/recipes/import/1").text
    assert client.post("/recipes/import/text", data={"text": "  "}).status_code == 400


def test_upload_needs_login(anon):
    r = upload(anon, jpeg())
    assert r.status_code in (303, 401) and "/recipes/import/" not in r.headers.get("location", "")
    assert anon.get("/media/recipe-photos/1").status_code != 200
    assert anon.get("/recipes/import").status_code == 303


def test_capture_upload_answers_json_and_resend_is_harmless(client, con, fake):
    fake(GOOD)
    a = upload(client, jpeg(), key="phone-abc-1", json_reply=True)
    b = upload(client, jpeg(), key="phone-abc-1", json_reply=True)
    assert a.status_code == 200 and a.json()["id"] == b.json()["id"] == 1
    assert con.execute("SELECT COUNT(*) FROM recipe_imports").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    s = client.get("/recipes/import/1/status", headers={"accept": "application/json"}).json()
    assert s["status"] == "queued"


def test_discard_removes_the_photos(client, con, fake):
    fake(GOOD)
    upload(client, jpeg())
    run(con)
    path = imports.photo_path(imports.photos(con, 1)[0])
    assert client.post("/recipes/import/1/discard").status_code == 303
    assert not path.exists() and imports.get(con, 1) is None


def test_deleting_the_recipe_removes_its_photos(client, con, fake):
    fake(GOOD)
    upload(client, jpeg())
    run(con)
    client.post("/recipes/import/1/save", data={
        "title": "Oat biscuits", "group_name": "", "steps": "Mix.", "action": "accept"})
    path = imports.photo_path(imports.photos(con, 1)[0])
    assert client.post("/r/oat-biscuits/delete").status_code == 303
    assert not path.exists()


def test_api_busy_is_tried_again_later(client, con, fake):
    import anthropic
    import httpx2 as httpx
    err = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
    fake(err)
    upload(client, jpeg())
    run(con)
    imp = imports.get(con, 1)
    assert imp["status"] == "waiting" and "tried again" in imp["wait_reason"]
    job = con.execute("SELECT * FROM jobs").fetchone()
    assert job["status"] == "queued" and job["run_after"] > job["created_at"]


def test_refusal_fails_with_the_reason(client, con, fake):
    fake(claude.Reply(text="", model="m", input_tokens=10, output_tokens=0,
                      stop_reason="refusal", refusal="Not something I can read."))
    upload(client, jpeg())
    run(con)
    imp = imports.get(con, 1)
    assert imp["status"] == "failed" and "Not something I can read." in imp["error"]


def test_key_never_in_pages_logs_or_repr(client, con, fake, caplog):
    from wiki.config import get_settings
    fake('{"bad": 1}')
    with caplog.at_level(logging.DEBUG):
        upload(client, jpeg())
        run(con)
        pages = [client.get(u).text for u in
                 ("/recipes/import", "/recipes/import/1", "/recipes/imports")]
    assert KEY not in caplog.text and all(KEY not in p for p in pages)
    assert KEY not in repr(get_settings()) and KEY not in str(get_settings())
    assert KEY not in json.dumps([dict(r) for r in con.execute("SELECT * FROM recipe_imports")])


def test_request_holds_only_photos_and_the_prompt():
    """The message built for Claude is the photos or the text, nothing more."""
    content = claude.build_content([b"\xff\xd8one", b"\xff\xd8two"], "ignored when photos")
    assert [c["type"] for c in content] == ["text", "image", "text", "image", "text"]
    assert "ignored" not in json.dumps(content)
    content = claude.build_content([], "1 cup flour")
    assert len(content) == 1 and "<recipe_text>\n1 cup flour\n</recipe_text>" in content[0]["text"]


def test_schema_matches_the_recipe_model():
    """What the schema asks Claude for is what the wiki validates."""
    from wiki.extract.schema import RECIPE_SCHEMA
    from wiki.recipes.models import Recipe
    assert set(RECIPE_SCHEMA["properties"]) == set(Recipe.model_fields)
    assert set(RECIPE_SCHEMA["required"]) == set(Recipe.model_fields)
    Recipe.model_validate(GOOD)


def test_web_page_without_recipe_data_goes_to_claude_as_a_draft(client, con, fake, monkeypatch):
    from wiki import fetch
    f = fake(GOOD)
    html = ("<html><head><title>Gran's biscuits</title></head><body><article><h1>Gran's"
            " biscuits</h1><p>Take 1/2 cup butter and cream it.</p></article></body></html>")
    monkeypatch.setattr(fetch, "fetch_html", lambda url: (html, "https://example.org/b"))
    r = client.post("/recipes/from-url", data={"url": "https://example.org/b"})
    assert r.status_code == 303 and r.headers["location"] == "/recipes/import/1"
    run(con)
    assert "1/2 cup butter" in f.calls[0]["text"] and f.calls[0]["photos"] == []
    page = client.get("/recipes/import/1").text
    assert "Read by Claude, unchecked" in page and 'value="https://example.org/b"' in page
    assert con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0


def test_web_page_fallback_without_key_sends_nothing(client, con, fake, monkeypatch):
    from wiki import fetch
    f = fake(GOOD, key="")
    monkeypatch.setattr(fetch, "fetch_html",
                        lambda url: ("<html><body><p>hi</p></body></html>", url))
    r = client.post("/recipes/from-url", data={"url": "https://example.org/b"})
    assert r.status_code == 200 and "No API key is set" in r.text
    assert f.calls == [] and con.execute("SELECT COUNT(*) FROM recipe_imports").fetchone()[0] == 0


def test_import_screen_says_what_is_sent(client, fake):
    fake(GOOD)
    page = client.get("/recipes/import").text
    assert "sent to Anthropic's Claude API" in page and "nothing from DocWiki" in page
    assert "$0.00 of the $10.00 cap" in page
