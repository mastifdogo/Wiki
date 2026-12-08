-- Questions put to DocWiki and what came back, kept so that the same
-- question is not paid for twice; and summaries DocWiki's Claude wrote,
-- which are drafts until a person accepts them.

CREATE TABLE questions (
    id          INTEGER PRIMARY KEY,
    question    TEXT NOT NULL,
    key         TEXT NOT NULL,              -- the question in lower case with single spaces
    status      TEXT NOT NULL,              -- answered | not_found | no_match | documents_only | refused | error
    answer      TEXT NOT NULL DEFAULT '',   -- Markdown with [[doc:N]] citations
    note        TEXT NOT NULL DEFAULT '',
    cited       TEXT NOT NULL DEFAULT '[]',     -- JSON: id, title, date, local_only of each
    retrieved   TEXT NOT NULL DEFAULT '[]',
    withheld_local_only INTEGER NOT NULL DEFAULT 0,
    docwiki_id  INTEGER,                    -- its number in DocWiki's own Ask history
    asked_at    TEXT NOT NULL
);
CREATE INDEX questions_key ON questions(key, id);

CREATE TABLE drafts (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,              -- tag | correspondent
    value       TEXT NOT NULL,
    title       TEXT NOT NULL,
    markdown    TEXT NOT NULL,              -- as Claude wrote it, then as edited here
    original    TEXT NOT NULL,              -- as Claude wrote it, never changed
    note        TEXT NOT NULL DEFAULT '',
    model       TEXT NOT NULL DEFAULT '',
    prompt      TEXT NOT NULL DEFAULT '',
    documents   TEXT NOT NULL DEFAULT '[]',
    withheld_local_only INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'unchecked',  -- unchecked | accepted | discarded
    page_id     INTEGER REFERENCES pages(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    accepted_at TEXT
);
CREATE INDEX drafts_page ON drafts(page_id);
