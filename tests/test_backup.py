"""Backups, export and import."""
import json
import tarfile

import pytest

from conftest import save
from wiki import backup, cli


def test_not_set_up_says_so_and_writes_nowhere(client, con, tmp_path):
    assert cli.main(["backup"]) == 1
    assert "Backups are not set up, so none are being made" in client.get("/settings/wiki").text
    page = client.get("/settings/backups").text
    assert "Backups are not set up" in page and 'value="folder"' not in page
    assert "Backups on the export" not in page
    assert not list(tmp_path.rglob("wiki-backup*"))


def test_a_folder_install_becomes_not_set_up(con):
    """Migration 008: a wiki that backed up to /backup is "not set up" after
    updating; NFS fields it had typed in but never used are not started on."""
    from wiki import db
    con.execute("INSERT OR REPLACE INTO backup_place (id, mode, server, export)"
                " VALUES (1, 'folder', 'nas', '/mnt/x')")
    con.execute("DELETE FROM schema_migrations WHERE name = '008_backup_nfs_only.sql'")
    con.commit()
    assert db.migrate(con) == ["008_backup_nfs_only.sql"]
    p = backup.place(con)
    assert p["mode"] == "nfs" and p["server"] == "" and p["export"] == ""
    assert not backup.configured(p) and backup.problem(p) == backup.NOT_SET_UP


def test_export_and_import_round_trip(client, con, tmp_path, monkeypatch):
    from test_imports import jpeg
    save(client, "Garden", "Tomatoes and [[Beans]]", tags="outside")
    client.post("/recipes/save", data={
        "title": "Soup", "group_name": "", "ing_group": "0", "ing_qty": "1 1/2",
        "ing_unit": "cups", "ing_item": "stock", "ing_note": "", "ing_scales": "1",
        "steps": "Heat."})
    client.post("/p/garden/attachments", files={"file": ("a.jpg", jpeg(), "image/jpeg")})
    out = tmp_path / "export.tar.gz"
    assert cli.main(["export", str(out)]) == 0

    other = tmp_path / "other"
    monkeypatch.setenv("WIKI_DATA_DIR", str(other))
    assert cli.main(["import", str(out)]) == 0
    from wiki import db
    c = db.connect()
    assert c.execute("SELECT body FROM pages WHERE slug = 'garden'").fetchone()[0] == \
        "Tomatoes and [[Beans]]"
    assert "1 1/2" in json.dumps(json.loads(
        c.execute("SELECT data FROM recipes").fetchone()[0])) or \
        c.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM page_revisions").fetchone()[0] == 1
    assert len(list((other / "media" / "attachments").iterdir())) == 1
    assert c.execute("SELECT COUNT(*) FROM pages_fts WHERE pages_fts MATCH 'tomatoes'"
                     ).fetchone()[0] == 1
    c.close()
    assert cli.main(["import", str(out)]) == 1                 # will not overwrite unasked
    assert cli.main(["import", str(out), "--replace"]) == 0


def test_import_refuses_other_files(tmp_path, con):
    bad = tmp_path / "x.tar.gz"
    with tarfile.open(bad, "w:gz") as tar:
        (tmp_path / "f").write_text("hi")
        tar.add(tmp_path / "f", "../escape")
    with pytest.raises(backup.BackupError):
        backup.restore(bad, replace=True)
    assert not (tmp_path.parent / "escape").exists()


def test_doctor_reports(con, capsys, tmp_path, monkeypatch):
    pem = ("-----BEGIN CERTIFICATE-----\nAAEC\n-----END CERTIFICATE-----\n")
    (tmp_path / "ca.crt").write_text(pem)
    monkeypatch.setenv("WIKI_CA_FILE", str(tmp_path / "ca.crt"))
    monkeypatch.setenv("TLS_NAMES", "wiki, wiki.lan 192.168.1.5")
    assert cli.main(["doctor"]) == 0                  # no export yet: a note, not a failure
    out = capsys.readouterr().out
    assert "AE:4B:32:80" in out and "wiki, wiki.lan, 192.168.1.5" in out and "FAIL" not in out
    for words in ("media folder", "free space for data", "0 waiting to be read; spent $0.00 of $10.00",
                  "Backups are not set up"):
        assert words in out, words
    backup.save_place(con, {"mode": "nfs", "server": "nas", "export": "tank", "directory": "wiki",
                            "uid": 990, "gid": 990, "keep_days": 30})
    assert cli.main(["doctor"]) == 1 and "FAIL" in capsys.readouterr().out   # saved but invalid
