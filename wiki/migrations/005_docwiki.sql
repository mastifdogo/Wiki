-- DocWiki: a small mirror of what documents exist (never their text or
-- files), and a place for small pieces of state.

CREATE TABLE documents (
    id            INTEGER PRIMARY KEY,      -- DocWiki's id: titles change, ids do not
    title         TEXT NOT NULL DEFAULT '',
    document_date TEXT,                     -- YYYY-MM-DD, or NULL
    tags          TEXT NOT NULL DEFAULT '[]',   -- JSON list
    local_only    INTEGER NOT NULL DEFAULT 0,   -- the owner's "never to an AI service" mark
    updated_at    TEXT NOT NULL DEFAULT '',     -- DocWiki's time of the last change
    web           TEXT NOT NULL DEFAULT '',     -- links.web: DocWiki's own page, relative to its address
    seen_at       TEXT NOT NULL                 -- when this wiki last heard of it
);
CREATE INDEX documents_date ON documents(document_date);

CREATE TABLE state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
