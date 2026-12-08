import http.server
import json
import threading

import pytest

from wiki import fetch, webimport

RECIPE = {
    "@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "name": "Some Site"},
        {"@type": ["Recipe", "NewsArticle"], "name": "Lemon &amp; Herb Chicken",
         "description": "<p>Easy   roast.</p>", "recipeYield": ["4", "4 servings"],
         "prepTime": "PT15M", "cookTime": "PT1H10M", "keywords": "dinner, chicken",
         "recipeIngredient": ["1 1/2 cups chicken stock, hot", "2 to 3 tablespoons olive oil",
                              "1 large chicken", "½ cup of cream", "Salt and pepper",
                              "2 (14 oz) cans tomatoes", "1 pinch saffron"],
         "recipeInstructions": [
             {"@type": "HowToStep", "text": "Heat the oven to 200 C."},
             {"@type": "HowToSection", "name": "Roast", "itemListElement": [
                 {"@type": "HowToStep", "text": "Roast <b>for</b> 1 hour."}]},
             "Rest, then carve."]}]}

PAGES = {
    "/recipe.html": "<html><head><title>x</title><script type='application/ld+json'>"
                    + json.dumps(RECIPE) + "</script></head><body>hi</body></html>",
    "/plain.html": "<html><body><p>No data here.</p></body></html>",
    "/article.html": """<html><head><title>Pruning Apple Trees | Garden Site</title></head><body>
      <nav><a href="/">Home</a> <a href="/shop">Shop</a></nav>
      <article><h1>Pruning Apple Trees</h1>
      <p>Prune in <strong>late winter</strong>, before <a href="/buds?x=1">the buds</a> open.
         Never use &lt;script&gt; or [[Fake Link]] tricks.</p>
      <script>alert(1)</script><aside>Buy our shears!</aside>
      <h2>Tools</h2><ul><li>Loppers</li><li>A <em>sharp</em> saw<ul><li>folding</li></ul></li></ul>
      <ol><li>Cut dead wood.</li><li>Open the centre.</li></ol>
      <blockquote>Less is more.</blockquote><img src="/tree.jpg" alt="tree">
      <p>It takes a long while for a neglected tree to come back, so spread the work over
         three winters and never take more than a third of the crown in one year.</p>
      </article><footer>Copyright</footer></body></html>""",
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        if body:
            self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


@pytest.fixture()
def web(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    real = fetch._public
    monkeypatch.setattr(fetch, "_public", lambda ip: ip == "127.0.0.1" or real(ip))
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_ingredient_lines():
    row = webimport.ingredient_row
    assert row("1 1/2 cups chicken stock, hot") == {
        "qty": "1 1/2", "unit": "cups", "item": "chicken stock", "note": "hot", "scales": True}
    assert (row("2 to 3 tablespoons olive oil")["qty"], row("2 to 3 tablespoons olive oil")["unit"]) \
        == ("2 to 3", "tablespoons")
    assert row("1 large chicken")["unit"] == "" and row("1 large chicken")["item"] == "large chicken"
    assert row("½ cup of cream")["item"] == "cream"
    # Nothing is guessed: what cannot be read stays as written, with no amount.
    assert row("Salt and pepper") == {"qty": "", "unit": "", "item": "Salt and pepper",
                                      "note": "", "scales": True}
    assert row("2 (14 oz) cans tomatoes")["item"] == "(14 oz) cans tomatoes"
    assert row("a handful of basil")["qty"] == ""


def test_recipe_from_web_address_fills_the_form_and_saves_nothing(client, con, web):
    r = client.post("/recipes/from-url", data={"url": web + "/recipe.html"})
    assert r.status_code == 200
    for want in ('value="Lemon &amp; Herb Chicken"', "Easy roast.", 'name="yield_amount" value="4"',
                 'name="yield_label" value="servings"', 'name="prep_minutes" value="15"',
                 'name="cook_minutes" value="70"', 'value="1 1/2"', 'value="chicken stock"',
                 'value="Salt and pepper"', "Heat the oven to 200 C.\nRoast for 1 hour.\nRest, then carve.",
                 'value="dinner, chicken"', f'name="source" value="{web}/recipe.html"',
                 "nothing was sent to Claude", "Nothing is saved yet"):
        assert want in r.text, want
    assert con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0


def test_page_without_recipe_data(client, con, web):
    r = client.post("/recipes/from-url", data={"url": web + "/plain.html"})
    assert "does not publish its recipe" in r.text and f'value="{web}/plain.html"' in r.text
    r = client.post("/recipes/from-url", data={"url": "http://192.168.1.1/recipe"})
    assert "private network" in r.text
    assert con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0


def test_wiki_page_from_web_address(client, con, web):
    r = client.post("/new/from-url", data={"url": web + "/article.html"})
    assert 'name="title" value="Pruning Apple Trees"' in r.text and "Nothing is saved yet" in r.text
    title, md = webimport.page_from_html(PAGES["/article.html"], web + "/article.html")
    assert title == "Pruning Apple Trees"
    assert f"Prune in **late winter**, before [the buds]({web}/buds?x=1) open." in md
    assert "## Tools" in md and "- Loppers\n- A *sharp* saw\n    - folding" in md
    assert "1. Cut dead wood.\n2. Open the centre." in md and "> Less is more." in md
    assert md.rstrip().endswith(f"Imported from <{web}/article.html>.")
    for gone in ("alert(1)", "Buy our shears", "Shop", "Copyright", "tree.jpg", "[[Fake"):
        assert gone not in md, gone
    assert "&lt;script>" in md       # the page's own text cannot become a tag
    assert con.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0
    assert "private network" in client.post("/new/from-url", data={"url": "http://10.0.0.1/"}).text
