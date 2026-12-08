# What the wiki could not do through DocWiki's API

Written for whoever works on DocWiki. The wiki talks to DocWiki only through
its JSON API (version 1.1) and was built to the `docwiki-api` skill; nothing
in DocWiki was read or changed. These are the places where the wiki's spec
asked for something the API does not offer, and what the wiki does instead.
None of them stops the wiki from working.

## 1. No thumbnails

**Wanted:** small images of documents for lists and search results.

**The API has:** full page images and the original file, per document.

**The wiki does:** lists show titles, dates and tags only. Page images are
loaded only on a document's own page.

**Would help:** a small image per document (first page, a few hundred pixels
wide), fetched with the same token.

## 2. Summaries only by one tag or one correspondent

**Wanted:** a draft page written from a chosen set of documents.

**The API has:** `POST /summaries` with a kind (`tag` or `correspondent`) and
one value.

**The wiki does:** "Draft a page" offers exactly those two choices. The
correspondent's name has to be typed as DocWiki spells it; a name that
matches nothing gives 404, which the wiki shows as "no documents to summarise".

**Would help:** summaries for a list of document ids, or for a search. A
less strict match on the correspondent's name would also help.

## 3. Ask and summaries need a full-access token

**Wanted:** a wiki that only ever reads, connected with a read-only token.

**The API has:** `ask` and `summaries` refused for a `--read-only` token.

**The wiki does:** it works with either kind of token. With a read-only one,
documents, search and scans work, and Ask and Draft a page show DocWiki's
refusal. The wiki itself never uploads to DocWiki or edits a document,
whichever token it holds.

**Would help:** a token that may read, ask and summarise, but not upload or
edit.

## Not gaps, but worth knowing

- The wiki's copy of the document list holds titles, dates and tags, not
  text, so every document search is a live request to DocWiki.
- The wiki asks for `/status` at most once a minute and for changed
  documents every five minutes (`updated_since`).
- After a 401 the wiki stops asking until its owner reconnects; after a 429
  it waits five minutes.
