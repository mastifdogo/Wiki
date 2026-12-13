-- Where backups go: the folder mounted at /backup (the default), or an NFS
-- export the wiki writes to itself. Chosen on the Settings page. NFS has no
-- password, so nothing secret is kept here.
CREATE TABLE backup_place (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    mode        TEXT NOT NULL DEFAULT 'folder',     -- folder | nfs
    server      TEXT NOT NULL DEFAULT '',
    export      TEXT NOT NULL DEFAULT '',
    directory   TEXT NOT NULL DEFAULT 'wiki',
    uid         INTEGER NOT NULL DEFAULT 990,
    gid         INTEGER NOT NULL DEFAULT 990,
    keep_days   INTEGER NOT NULL DEFAULT 30,
    updated_at  TEXT NOT NULL DEFAULT ''
);
