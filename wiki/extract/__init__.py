"""Recipe extraction with the Claude API.

This package is the only place the wiki talks to an outside service, and
the only things it sends are recipe photos, pasted recipe text and recipe
web pages the owner chose to import. It must never import anything from
the DocWiki code: tests/test_extract_boundary.py enforces that."""
