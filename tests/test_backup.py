"""Backups, export and import."""
import json
import tarfile
from pathlib import Path

import pytest

from conftest import save
from wiki import backup, cli


@pytest.fixture()
def bdir(tmp_path, monkeypatch):
    d = tmp_path / "backup"
    d.mkdir()
    monkeypatch.setenv("WIKI_BACKUP_DIR", str(d))
    monkeypatch.setenv("WIKI_BACKUP_ANY_DIR", "1")
    return d


def test_backup_missing_warns_and_writes_nowhere(client, con, tmp_path, monkeypatch):
    monkeypatch.setenv("WIKI_BACKUP_DIR", str(tmp_path / "nope"))
    assert cli.main(["backup"]) == 1
    page = client.get("/settings").text
    assert "does not exist, so no backups are being made" in page
    assert not list(tmp_path.rglob("wiki-backup-*"))


def test_backup_dir_that_is_not_a_mount_is_refused(client, con, tmp_path, monkeypatch):
    d = tmp_path / "plain"
    d.mkdir()
    monkeypatch.setenv("WIKI_BACKUP_DIR", str(d))
    with pytest.raises(backup.BackupError, match="not a mount"):
        backup.run()
    assert list(d.iterdir()) == []
    assert "not a mount" in client.get("/settings").text


def test_backup_holds_data_and_no_secrets(client, con, bdir, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SECRETKEY")
    monkeypatch.setenv("DOCWIKI_TOKEN", "dwk_SECRETTOKEN")
    save(client, "Garden", "Tomatoes")
    path = backup.run()
    with tarfile.open(path) as tar:
        names = tar.getnames()
        blob = b"".join(tar.extractfile(m).read() for m in tar.getmembers() if m.isfile())
    assert "wiki.db" in names and "MANIFEST.json" in names
    assert not any("env" in n or n.endswith((".key", ".crt")) for n in names)
    assert b"SECRETKEY" not in blob and b"SECRETTOKEN" not in blob and b"Tomatoes" in blob
    assert "Working" in client.get("/settings").text


def test_old_backups_are_pruned(client, con, bdir, monkeypatch):
    monkeypatch.setenv("WIKI_BACKUP_KEEP", "2")
    for n in range(4):
        (bdir / f"wiki-backup-2026010{n}-000000.tar.gz").write_bytes(b"x")
    new = backup.run()
    left = sorted(p.name for p in bdir.iterdir())
    assert left == ["wiki-backup-20260103-000000.tar.gz", Path(new).name]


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


def test_doctor_reports(con, bdir, capsys, tmp_path, monkeypatch):
    pem = ("-----BEGIN CERTIFICATE-----\nAAEC\n-----END CERTIFICATE-----\n")
    (tmp_path / "ca.crt").write_text(pem)
    monkeypatch.setenv("WIKI_CA_FILE", str(tmp_path / "ca.crt"))
    monkeypatch.setenv("TLS_NAMES", "wiki, wiki.lan 192.168.1.5")
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "AE:4B:32:80" in out and "wiki, wiki.lan, 192.168.1.5" in out and "FAIL" not in out
    for words in ("media folder", "free space for data", "0 waiting to be read; spent $0.00 of $10.00",
                  "is a mount owned by", "free space for backups"):
        assert words in out, words
    monkeypatch.setenv("WIKI_BACKUP_DIR", str(tmp_path / "gone"))
    assert cli.main(["doctor"]) == 1 and "FAIL" in capsys.readouterr().out
