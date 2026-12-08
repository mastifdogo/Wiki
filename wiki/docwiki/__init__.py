"""Everything that talks to DocWiki, the separate document archive.

Only through its JSON API (/api/v1), with docwiki_client.py, which is the
docwiki-api skill's client copied in unchanged. The wiki is read-only towards
DocWiki. Document text fetched here is shown to the owner and goes nowhere
else: nothing under wiki/extract may import this package (a test checks)."""
