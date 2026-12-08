"""Markdown rendering: raw HTML off, [[wiki links]], [?] kept as written."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html import escape
from typing import Callable

from markdown_it import MarkdownIt

KINDS = ("recipe", "doc")


def slugify(title: str) -> str:
    """The key a page name resolves to: 'Tomato  Soup!' -> 'tomato-soup'."""
    s = unicodedata.normalize("NFKC", title).casefold().strip()
    s = re.sub(r"[^\w]+", "-", s, flags=re.UNICODE).strip("-_")
    return s


@dataclass(frozen=True)
class WikiLink:
    kind: str    # 'page', 'recipe' or 'doc'
    key: str     # slug, or document id as text
    name: str    # the name as written
    label: str   # words to show ('' if none were given)


def parse_link(inner: str) -> WikiLink | None:
    target, _, label = inner.partition("|")
    target, label = target.strip(), label.strip()
    kind = "page"
    head, sep, rest = target.partition(":")
    if sep and head.strip().lower() in KINDS:
        kind, target = head.strip().lower(), rest.strip()
    if kind == "doc":
        if not target.isdigit():
            return None
        return WikiLink("doc", str(int(target)), target, label)
    key = slugify(target)
    if not key:
        return None
    return WikiLink(kind, key, target, label)


def _wikilink_rule(state, silent: bool) -> bool:
    src, pos = state.src, state.pos
    if not src.startswith("[[", pos):
        return False
    end = src.find("]]", pos + 2)
    if end < 0:
        return False
    inner = src[pos + 2:end]
    if "\n" in inner or "[" in inner or parse_link(inner) is None:
        return False
    if not silent:
        token = state.push("wikilink", "", 0)
        token.content = inner
    state.pos = end + 2
    return True


# A resolver turns a link into (href, text, css class), or None to leave
# the link as written.
Resolver = Callable[[WikiLink], "tuple[str, str, str] | None"]


def _render_wikilink(self, tokens, idx, options, env) -> str:
    token = tokens[idx]
    link = parse_link(token.content)
    env.setdefault("links", []).append(link)
    resolver: Resolver | None = env.get("resolver")
    resolved = resolver(link) if resolver else None
    if resolved is None:
        return escape("[[" + token.content + "]]")
    href, text, css = resolved
    return f'<a class="{escape(css)}" href="{escape(href)}">{escape(text)}</a>'


def _make() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False, "linkify": False})
    md.enable("table").enable("strikethrough")
    md.inline.ruler.before("link", "wikilink", _wikilink_rule)
    md.add_render_rule("wikilink", _render_wikilink)
    return md


_md = _make()


def render(text: str, resolver: Resolver | None = None) -> str:
    return _md.render(text, {"resolver": resolver})


def extract_links(text: str) -> list[WikiLink]:
    """Links in a text, ignoring anything inside code."""
    env: dict = {}
    _md.render(text, env)
    seen, out = set(), []
    for link in env.get("links", []):
        if (link.kind, link.key) not in seen:
            seen.add((link.kind, link.key))
            out.append(link)
    return out
