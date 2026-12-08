-- Recipes. `data` is the whole recipe as JSON in the shape of
-- wiki.recipes.models.Recipe; quantities are exact fractions (n over d).
CREATE TABLE recipes (
    id         INTEGER PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'published',   -- 'draft' until accepted
    data       TEXT NOT NULL,
    rev_no     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE recipe_revisions (
    id         INTEGER PRIMARY KEY,
    recipe_id  INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    rev_no     INTEGER NOT NULL,
    title      TEXT NOT NULL,
    data       TEXT NOT NULL,
    comment    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (recipe_id, rev_no)
);

CREATE TABLE recipe_tags (
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    tag       TEXT NOT NULL,
    PRIMARY KEY (recipe_id, tag)
);
CREATE INDEX recipe_tags_tag ON recipe_tags(tag);

CREATE TABLE recipe_redirects (
    slug       TEXT PRIMARY KEY,
    recipe_id  INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE recipes_fts USING fts5(
    title, ingredients, steps, tags, other, tokenize = 'unicode61 remove_diacritics 2'
);
