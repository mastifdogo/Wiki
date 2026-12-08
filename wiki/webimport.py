"""Reading a web page the owner asked for: a recipe from the page's own
recipe data, or the article as Markdown. Nothing here calls an outside
service other than fetching the page itself."""
from __future__ import annotations

import json
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from .recipes import forms
from .recipes.models import _NUM, _RANGE_SEP, QuantityError, parse_quantity

# ---------------------------------------------------------------- recipes

MEASURES = {"tsp", "tsp.", "teaspoon", "teaspoons", "tbsp", "tbsp.", "tbs", "tablespoon",
            "tablespoons", "cup", "cups", "oz", "oz.", "ounce", "ounces", "lb", "lbs", "lb.",
            "pound", "pounds", "g", "gram", "grams", "kg", "kilogram", "kilograms", "ml",
            "millilitre", "millilitres", "milliliter", "milliliters", "l", "litre", "litres",
            "liter", "liters", "pinch", "pinches", "dash", "clove", "cloves", "can", "cans",
            "tin", "tins", "stick", "sticks", "slice", "slices", "bunch", "sprig", "sprigs",
            "pint", "pints", "quart", "quarts", "gallon", "gallons"}


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.blocks, self._on = [], False

    def handle_starttag(self, tag, attrs):
        if tag == "script" and (dict(attrs).get("type") or "").lower() == "application/ld+json":
            self._on = True
            self.blocks.append("")

    def handle_endtag(self, tag):
        if tag == "script":
            self._on = False

    def handle_data(self, data):
        if self._on:
            self.blocks[-1] += data


def _walk(node):
    if isinstance(node, list):
        for x in node:
            yield from _walk(x)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "mainEntityOfPage"):
            if key in node:
                yield from _walk(node[key])


def find_recipe(html: str) -> dict | None:
    """The page's schema.org Recipe data, if it publishes any."""
    parser = _Scripts()
    parser.feed(html)
    for block in parser.blocks:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in _walk(data):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if "Recipe" in kinds:
                return node
    return None


def _text(value) -> str:
    """Plain text from a value that may be a string, a list or an object."""
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("text") or value.get("name") or ""
    if not isinstance(value, (str, int, float)):
        return ""
    s = re.sub(r"<[^>]+>", " ", unescape(str(value)))
    return re.sub(r"\s+", " ", s).strip()


def _minutes(value) -> str:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", _text(value).upper())
    if not m or not any(m.groups()):
        return ""
    d, h, mins = (int(x or 0) for x in m.groups())
    return str(d * 1440 + h * 60 + mins)


def ingredient_row(line: str) -> dict:
    """'1 1/2 cups flour, sifted' -> amount, unit, ingredient, preparation.
    Anything that cannot be read with certainty stays in the ingredient as written."""
    line = _text(line)
    row = dict(forms.BLANK_ROW, item=line)
    m = re.match(rf"({_NUM}(?:{_RANGE_SEP.pattern}{_NUM})?)\s+(.*)$", line)
    if not m:
        return row
    try:
        if parse_quantity(m.group(1)) is None:
            return row
    except QuantityError:
        return row
    rest = m.group(2)
    unit = ""
    first, _, after = rest.partition(" ")
    if first.lower() in MEASURES and after:
        unit, rest = first, after
        if rest.lower().startswith("of "):
            rest = rest[3:]
    item, sep, note = rest.partition(", ")
    return dict(row, qty=m.group(1).strip(), unit=unit, item=item.strip(), note=note.strip())


def _steps(value) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        parts = re.split(r"\n+|(?<=</p>)|(?<=</li>)", value)
        return [t for t in (_text(p) for p in parts) if t]
    if isinstance(value, dict):
        value = [value]
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and "itemListElement" in item:
            out += _steps(item["itemListElement"])
        else:
            t = _text(item)
            if t:
                out.append(t)
    return out


def recipe_form(node: dict, url: str) -> dict:
    """The page's recipe data in the shape of the recipe form, for checking."""
    form = forms.blank(_text(node.get("name"))[:200])
    form["description"] = _text(node.get("description"))
    y = node.get("recipeYield")
    for candidate in (y if isinstance(y, list) else [y]):
        m = re.match(rf"\s*({_NUM})\s*(.*)$", _text(candidate))
        if m:
            form["yield_amount"], form["yield_label"] = m.group(1).strip(), m.group(2)[:60] or "servings"
            if m.group(2):
                break
    form["prep_minutes"] = _minutes(node.get("prepTime"))
    form["cook_minutes"] = _minutes(node.get("cookTime"))
    ingredients = node.get("recipeIngredient") or node.get("ingredients") or []
    if isinstance(ingredients, str):
        ingredients = [ingredients]
    rows = [ingredient_row(i) for i in ingredients if _text(i)]
    form["groups"] = [{"name": "", "rows": rows or [dict(forms.BLANK_ROW)]}]
    form["steps"] = "\n".join(_steps(node.get("recipeInstructions")))
    keywords = node.get("keywords") or []
    if isinstance(keywords, str):
        keywords = keywords.split(",")
    form["tags"] = ", ".join(t for t in (_text(k) for k in keywords[:8]) if t)
    form["source"] = url[:500]
    return form


# ---------------------------------------------------------------- pages

SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg",
        "iframe", "button", "template", "select", "dialog", "figure"}
BLOCK = {"p", "div", "section", "article", "main", "table", "tr", "dl", "dt", "dd"}
INLINE = {"strong": "**", "b": "**", "em": "*", "i": "*", "code": "`"}


class _Markdown(HTMLParser):
    """HTML to plain Markdown, for the part of the page inside `root`."""

    def __init__(self, root: str, base: str):
        super().__init__(convert_charrefs=True)
        self.root, self.base = root, base
        self.out: list[str] = []
        self.depth = 0          # inside root
        self.skip = 0           # inside a skipped element
        self.lists: list[list] = []
        self.pre = 0
        self.href: list[str | None] = []
        self.quote = 0

    def _block(self):
        text = "".join(self.out).rstrip(" ")
        if text and not text.endswith("\n\n"):
            self.out.append("\n" if text.endswith("\n") else "\n\n")

    def handle_starttag(self, tag, attrs):
        if tag == self.root:
            self.depth += 1
        if not self.depth:
            return
        if tag in SKIP:
            self.skip += 1
        if self.skip:
            return
        a = dict(attrs)
        if re.fullmatch(r"h[1-6]", tag):
            self._block()
            self.out.append("#" * int(tag[1]) + " ")
        elif tag in BLOCK:
            self._block()
        elif tag == "br":
            self.out.append("\n")
        elif tag == "hr":
            self._block()
            self.out.append("---\n\n")
        elif tag in ("ul", "ol"):
            if not self.lists:
                self._block()
            self.lists.append([tag, 0])
        elif tag == "li":
            if self.lists:
                self.lists[-1][1] += 1
                kind, n = self.lists[-1]
                self.out.append("\n" + "    " * (len(self.lists) - 1)
                                + (f"{n}. " if kind == "ol" else "- "))
        elif tag == "blockquote":
            self._block()
            self.quote += 1
            self.out.append("> ")
        elif tag == "pre":
            self._block()
            self.pre += 1
            self.out.append("```\n")
        elif tag in INLINE and not self.pre:
            self.out.append(INLINE[tag])
        elif tag == "a":
            href = urljoin(self.base, a.get("href") or "")
            ok = urlsplit(href).scheme in ("http", "https") and not re.search(r"[\s()<>]", href)
            self.href.append(href if ok else None)
            if ok:
                self.out.append("[")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if self.depth and not self.skip:
            if re.fullmatch(r"h[1-6]", tag) or tag in BLOCK:
                self._block()
            elif tag in ("ul", "ol") and self.lists:
                self.lists.pop()
                if not self.lists:
                    self._block()
            elif tag == "blockquote" and self.quote:
                self.quote -= 1
                self._block()
            elif tag == "pre" and self.pre:
                self.pre -= 1
                self.out.append("\n```\n\n")
            elif tag in INLINE and not self.pre:
                self.out.append(INLINE[tag])
            elif tag == "a" and self.href:
                href = self.href.pop()
                if href:
                    self.out.append(f"]({href})")
        if self.depth and tag in SKIP and self.skip:
            self.skip -= 1
        if tag == self.root and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth or self.skip:
            return
        if self.pre:
            self.out.append(data)
            return
        text = re.sub(r"\s+", " ", data)
        if text == " " and (not self.out or self.out[-1].endswith(("\n", " "))):
            return
        if self.out and self.out[-1].endswith("\n"):
            text = text.lstrip()
        # Keep what the page says from being read as a [[link]] or a tag.
        self.out.append(text.replace("[[", "[ [").replace("<", "&lt;"))

    def result(self) -> str:
        text = "".join(self.out)
        text = re.sub(r"[ \t]+\n", "\n", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def page_from_html(html: str, url: str) -> tuple[str, str]:
    """(title, Markdown) for the main text of a web page."""
    body = ""
    for root in ("article", "main", "body"):
        parser = _Markdown(root, url)
        parser.feed(html)
        body = parser.result()
        if len(body) >= 200:
            break
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    h1 = re.search(r"^# (.+)$", body, re.M)
    title = re.sub(r"\s+", " ", unescape(m.group(1))).strip() if m else ""
    if h1 and (not title or h1.group(1).strip().casefold() in title.casefold()):
        title = h1.group(1).strip()      # the heading without the site's name after it
    title = re.sub(r"[*`\[\]]", "", title)[:200] or urlsplit(url).hostname or "Imported page"
    body = re.sub(r"\A# .+\n*", "", body)
    return title, f"{body}\n\n---\n\nImported from <{url}>.\n"
