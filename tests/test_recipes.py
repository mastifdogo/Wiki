import io
import json
import zipfile

from conftest import save

SOUP = {
    "title": "Tomato Soup", "description": "A plain soup. Good with [[Bread]].",
    "yield_amount": "4", "yield_label": "servings", "prep_minutes": "15", "cook_minutes": "70",
    "group_name": ["", "To serve"],
    "ing_group": ["0", "0", "0", "0", "0", "1"],
    "ing_qty": ["1 1/2", "2-3", "", "1", "⅓", "4"],
    "ing_unit": ["cups", "tbsp", "", "", "cup", ""],
    "ing_item": ["stock", "olive oil", "salt", "9 inch pan", "cream", "slices of bread"],
    "ing_note": ["hot", "", "to taste", "", "", "toasted"],
    "ing_scales": ["1", "1", "1", "0", "1", "1"],
    "steps": "1. Warm the oil.\n\n2) Add {{1 cup|stock}} and simmer 20 minutes at 180 C.\nPour into the {{9 inch|9 inch pan}}.",
    "notes": "From gran. See [[recipe:Bread Rolls]].", "source": "Gran's card",
    "tags": "Dinner, soup", "recipe_id": "", "base_rev": "0", "comment": "",
}


def post(client, **over):
    return client.post("/recipes/save", data={**SOUP, **over})


def stored(con, slug="tomato-soup"):
    return json.loads(con.execute("SELECT data FROM recipes WHERE slug = ?", (slug,)).fetchone()["data"])


def test_hand_typed_recipe_is_stored_as_exact_fractions(client, con):
    assert post(client).headers["location"] == "/r/tomato-soup"
    r = stored(con)
    ings = r["groups"][0]["ingredients"]
    assert ings[0]["quantity"] == {"min": {"n": 3, "d": 2}, "max": None}
    assert ings[1]["quantity"] == {"min": {"n": 2, "d": 1}, "max": {"n": 3, "d": 1}}
    assert ings[2]["quantity"] is None and ings[2]["note"] == "to taste"
    assert ings[3]["scales"] is False and ings[0]["scales"] is True
    assert ings[4]["quantity"]["min"] == {"n": 1, "d": 3}
    assert r["groups"][1]["name"] == "To serve"
    assert r["yield_amount"] == {"n": 4, "d": 1} and r["yield_label"] == "servings"
    assert r["steps"] == ["Warm the oil.", "Add {{1 cup|stock}} and simmer 20 minutes at 180 C.",
                          "Pour into the {{9 inch|9 inch pan}}."]
    assert r["tags"] == ["dinner", "soup"]


def test_recipe_page(client):
    post(client)
    html = client.get("/r/tomato-soup").text
    assert 'type="range" id="scale-range" min="0.25" max="4" step="0.25" value="1"' in html
    assert """data-q='{"max": null, "min": {"d": 2, "n": 3}}' data-unit="cups" data-scales="1">1½ cups</span>""" in html
    assert ">2–3 tbsp</span>" in html and ">⅓ cup</span>" in html
    assert 'data-scales="0">9 inch</span>' in html          # in the step, from its ingredient
    assert '<span class="item">salt</span><span class="prep">, to taste</span>' in html
    assert "1× · 4 servings" in html
    assert "1 h 10 min" in html and "1 h 25 min" in html    # cook, total
    assert 'data-unmarked="0"' in html                      # 20 minutes and 180 C are not amounts
    assert 'class="wikilink wanted" href="/new?title=Bread"' in html
    assert 'href="/recipes/new?title=Bread%20Rolls"' in html
    assert '<span class="label">Recipes</span>' in html and 'href="/recipes/new"' in html


def test_unmarked_amounts_in_steps_are_noticed(client):
    post(client, steps="Stir in 2 cups of the stock.")
    assert 'data-unmarked="1"' in client.get("/r/tomato-soup").text


def test_bad_amount_keeps_the_form(client, con):
    data = {**SOUP, "ing_qty": ["lots", "2-3", "", "1", "⅓", "4"]}
    r = client.post("/recipes/save", data=data)
    assert r.status_code == 400 and "“lots” is not an amount" in r.text
    assert 'value="lots"' in r.text and 'value="olive oil"' in r.text
    assert con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0


def test_revisions_diff_restore(client, con):
    post(client)
    rid = con.execute("SELECT id FROM recipes").fetchone()["id"]
    q = list(SOUP["ing_qty"]); q[0] = "2"
    post(client, recipe_id=str(rid), base_rev="1", ing_qty=q, comment="more stock")
    post(client, recipe_id=str(rid), base_rev="2", ing_qty=q)   # no change, no revision
    assert con.execute("SELECT rev_no FROM recipes").fetchone()["rev_no"] == 2
    d = client.get("/r/tomato-soup/diff?a=1&b=2").text
    assert "1½ cups stock, hot" in d and "2 cups stock, hot" in d
    assert "more stock" in client.get("/r/tomato-soup/history").text
    assert "1½ cups" in client.get("/r/tomato-soup/rev/1").text
    assert client.post("/r/tomato-soup/restore/1").status_code == 303
    assert stored(con)["groups"][0]["ingredients"][0]["quantity"]["min"] == {"n": 3, "d": 2}
    assert con.execute("SELECT COUNT(*) FROM recipe_revisions").fetchone()[0] == 3
    r = post(client, recipe_id=str(rid), base_rev="1", title="Tomato Soup")
    assert r.status_code == 409


def test_rename_links_and_backlinks(client, con):
    post(client)
    save(client, "Home", "Try the [[recipe:Tomato Soup]] or [[recipe:tomato soup|soup]].")
    home = client.get("/p/home").text
    assert '<a class="wikilink recipelink" href="/r/tomato-soup">Tomato Soup</a>' in home
    assert '<a href="/p/home">Home</a>' in client.get("/r/tomato-soup").text
    rid = con.execute("SELECT id FROM recipes").fetchone()["id"]
    post(client, recipe_id=str(rid), base_rev="1", title="Roast Tomato Soup")
    assert client.get("/r/tomato-soup").headers["location"] == "/r/roast-tomato-soup"
    assert 'href="/r/roast-tomato-soup">Tomato Soup</a>' in client.get("/p/home").text
    assert '<a href="/p/home">Home</a>' in client.get("/r/roast-tomato-soup").text
    # A recipe's own links count as backlinks on pages, and as wanted pages.
    assert "Roast Tomato Soup" in client.get("/wanted").text
    save(client, "Bread", "x")
    assert '<a href="/r/roast-tomato-soup">Roast Tomato Soup</a> <span class="muted">recipe' \
        in client.get("/p/bread").text
    assert post(client, title="roast tomato soup").status_code == 400    # name taken


def test_search_groups(client):
    post(client)
    save(client, "Stock notes", "How to make stock.")
    html = client.get("/search?q=stock").text
    assert html.index("Wiki pages") < html.index("/p/stock-notes") < html.index('id="g-recipes"') \
        < html.index("/r/tomato-soup")
    for q in ("olive", "simmer", "dinner", "tomat", "toasted"):
        assert "/r/tomato-soup" in client.get(f"/search?q={q}").text, q
    assert "No recipe matches" in client.get("/search?q=parsnip").text


def test_markdown_export(client):
    post(client)
    r = client.get("/r/tomato-soup/export.md")
    assert r.headers["content-type"].startswith("text/markdown")
    assert "tomato-soup.md" in r.headers["content-disposition"]
    md = r.text
    assert md.startswith("# Tomato Soup\n\nA plain soup.")
    for line in ("- Makes: 4 servings", "- Prep: 15 min", "- Cook: 1 h 10 min",
                 "- Tags: dinner, soup", "- Source: Gran's card", "## Ingredients",
                 "- 1½ cups stock, hot", "- 2–3 tbsp olive oil", "- salt, to taste",
                 "- ⅓ cup cream", "### To serve", "- 4 slices of bread, toasted",
                 "2. Add 1 cup and simmer 20 minutes at 180 C.", "3. Pour into the 9 inch.",
                 "## Notes"):
        assert line in md, line
    assert "⟦" not in md and "{{" not in md and "Scaled" not in md


def test_export_template_for_scaled_download(client):
    post(client)
    t = client.get("/r/tomato-soup/export.json").json()
    assert t["yield"] == {"n": 4, "d": 1} and t["yield_label"] == "servings"
    assert "- ⟦0⟧ stock, hot" in t["template"] and "⟦note⟧\n## Ingredients" in t["template"]
    assert "- Makes: ⟦yield⟧ servings" in t["template"]
    assert t["slots"][0] == {"q": {"min": {"n": 3, "d": 2}, "max": None}, "unit": "cups", "scales": True}
    pan = [s for s in t["slots"] if s["unit"] == "inch"]
    assert pan and all(s["scales"] is False for s in pan)
    # Every slot in the text has an entry, and the other way round.
    import re
    assert sorted(int(n) for n in re.findall(r"⟦(\d+)⟧", t["template"])) == list(range(len(t["slots"])))


def test_bulk_export_list_and_print(client):
    post(client)
    post(client, title="Bread Rolls", tags="baking")
    z = zipfile.ZipFile(io.BytesIO(client.get("/recipes/export.zip").content))
    assert sorted(z.namelist()) == ["recipes/bread-rolls.md", "recipes/tomato-soup.md"]
    assert z.read("recipes/bread-rolls.md").decode().startswith("# Bread Rolls")
    listing = client.get("/recipes").text
    assert "/r/bread-rolls" in listing and "4 servings" in listing
    tagged = client.get("/recipes?tag=baking").text
    assert "/r/bread-rolls" in tagged and "/r/tomato-soup" not in tagged
    p = client.get("/r/tomato-soup/print?m=1.5").text
    assert 'data-from-url="1"' in p and 'id="scaled-note"' in p and 'class="top"' not in p
    assert "1½ cups" in p


def test_delete_recipe(client, con):
    post(client)
    save(client, "Home", "[[recipe:Tomato Soup]]")
    assert "all 1 revision " in client.get("/r/tomato-soup/delete").text
    assert client.post("/r/tomato-soup/delete").headers["location"] == "/recipes"
    assert client.get("/r/tomato-soup").status_code == 404
    assert "/r/tomato-soup" not in client.get("/search?q=tomato").text
    assert 'class="wikilink wanted"' in client.get("/p/home").text
    assert con.execute("SELECT COUNT(*) FROM recipe_revisions").fetchone()[0] == 0


def test_recipes_need_login(anon):
    for path in ("/recipes", "/recipes/new", "/r/x", "/r/x/export.md", "/recipes/export.zip"):
        assert anon.get(path).status_code == 303, path
    assert anon.post("/recipes/save", data=SOUP).status_code == 401


def test_recipe_text_is_escaped(client):
    post(client, title="<b>Soup</b>", ing_item=["<script>x</script>"] + SOUP["ing_item"][1:],
         notes="<img src=x onerror=alert(1)>", steps="Mix <i>well</i>")
    html = client.get("/r/b-soup-b").text
    assert "<script>x" not in html and "<img src=x" not in html and "<i>well" not in html
    assert "&lt;script&gt;x" in html


def test_quantity_text_forms():
    from fractions import Fraction
    from wiki.recipes.models import QuantityError, format_quantity, parse_quantity
    import pytest
    cases = {"1 1/2": "1½", "1½": "1½", "½": "½", "3/4": "¾", "0.25": "¼", "2": "2",
             "2-3": "2–3", "2 to 3": "2–3", "1/2-3/4": "½–¾", "5/16": "5/16", "one": "1",
             "1 5/16": "1 5/16", "12": "12"}
    for text, want in cases.items():
        assert format_quantity(parse_quantity(text)) == want, text
    assert parse_quantity("") is None and parse_quantity("  ") is None
    assert parse_quantity("0.1").min.value() == Fraction(1, 10)
    for bad in ("abc", "1/0", "3-2", "0", "-1", "1.5½", "2 cups"):
        with pytest.raises(QuantityError):
            parse_quantity(bad)
