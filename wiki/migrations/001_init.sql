-- Login: one user.
CREATE TABLE auth (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    password_hash TEXT NOT NULL,
    must_change   INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL
);

CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    trusted    INTEGER NOT NULL DEFAULT 0,
    user_agent TEXT NOT NULL DEFAULT ''
);

-- Pages. The slug is the key that [[links]] resolve to.
CREATE TABLE pages (
    id         INTEGER PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    rev_no     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE page_revisions (
    id         INTEGER PRIMARY KEY,
    page_id    INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    rev_no     INTEGER NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '',   -- comma-separated, as saved
    comment    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (page_id, rev_no)
);

CREATE TABLE page_tags (
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    tag     TEXT NOT NULL,
    PRIMARY KEY (page_id, tag)
);
CREATE INDEX page_tags_tag ON page_tags(tag);

-- A renamed page leaves its old slug here.
CREATE TABLE redirects (
    slug       TEXT PRIMARY KEY,
    page_id    INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

-- Every [[link]] found in a saved text. src_kind/target_kind are
-- 'page', 'recipe' or 'doc'; target_key is a slug, or a document id.
CREATE TABLE links (
    src_kind     TEXT NOT NULL,
    src_id       INTEGER NOT NULL,
    target_kind  TEXT NOT NULL,
    target_key   TEXT NOT NULL,
    target_label TEXT NOT NULL DEFAULT '',  -- the name as written, for the wanted list
    PRIMARY KEY (src_kind, src_id, target_kind, target_key)
);
CREATE INDEX links_target ON links(target_kind, target_key);

CREATE TABLE attachments (
    id          INTEGER PRIMARY KEY,
    page_id     INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    media_type  TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE VIRTUAL TABLE pages_fts USING fts5(
    title, body, tags, tokenize = 'unicode61 remove_diacritics 2'
);
