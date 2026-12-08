-- Recipe imports: photos, a PDF, pasted text or a web page, read by Claude
-- into a draft that is published only when the owner accepts it.
CREATE TABLE recipe_imports (
    id             INTEGER PRIMARY KEY,
    kind           TEXT NOT NULL,                 -- 'photos', 'text' or 'web'
    status         TEXT NOT NULL DEFAULT 'queued',
        -- queued, waiting (no key / cap reached / try later), reading,
        -- ready (draft to review), failed, accepted, discarded
    wait_reason    TEXT NOT NULL DEFAULT '',
    error          TEXT NOT NULL DEFAULT '',
    source_text    TEXT NOT NULL DEFAULT '',      -- pasted text, or the web page's text
    source_url     TEXT NOT NULL DEFAULT '',
    result_json    TEXT NOT NULL DEFAULT '',      -- what Claude returned, validated
    draft_form     TEXT NOT NULL DEFAULT '',      -- the review form as last saved
    recipe_id      INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
    client_key     TEXT UNIQUE,                   -- lets a phone resend without duplicates
    model          TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT '',
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    cost_usd       REAL NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

-- Photos are kept with the import and, once accepted, with the recipe.
CREATE TABLE recipe_photos (
    id            INTEGER PRIMARY KEY,
    import_id     INTEGER NOT NULL REFERENCES recipe_imports(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL DEFAULT 'photo',  -- 'photo', or 'original' for an uploaded PDF
    position      INTEGER NOT NULL,
    stored_name   TEXT NOT NULL,
    media_type    TEXT NOT NULL,
    original_name TEXT NOT NULL DEFAULT '',
    width         INTEGER NOT NULL DEFAULT 0,
    height        INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE INDEX recipe_photos_import ON recipe_photos(import_id, position);

ALTER TABLE recipes ADD COLUMN import_id INTEGER REFERENCES recipe_imports(id) ON DELETE SET NULL;

-- Work for the worker service.
CREATE TABLE jobs (
    id         INTEGER PRIMARY KEY,
    kind       TEXT NOT NULL,
    ref_id     INTEGER NOT NULL,
    status     TEXT NOT NULL DEFAULT 'queued',    -- queued, running, done, failed
    run_after  TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX jobs_next ON jobs(status, run_after);

-- Every call to the Claude API, for the monthly spend cap.
CREATE TABLE llm_usage (
    id             INTEGER PRIMARY KEY,
    import_id      INTEGER,
    at             TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    input_tokens   INTEGER NOT NULL,
    output_tokens  INTEGER NOT NULL,
    cost_usd       REAL NOT NULL
);
CREATE INDEX llm_usage_at ON llm_usage(at);
