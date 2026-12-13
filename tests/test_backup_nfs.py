"""Settings → Backups with an NFS export, against the fake NFSv4.2 server."""
import io
import tarfile

import pytest

from conftest import save
from fake_nfs import start_fake_nfs
from wiki import backup, cli

FORM = {"mode": "nfs", "server": "127.0.0.1", "export": "/mnt/tank/backups", "directory": "wiki",
        "uid": "3000", "gid": "3001", "keep_days": "30"}


@pytest.fixture()
def nas(tmp_path, monkeypatch):
    root = tmp_path / "nas"
    exp = root / "mnt" / "tank" / "backups"
    exp.mkdir(parents=True)
    srv = start_fake_nfs(str(root))
    monkeypatch.setenv("NFS_CLIENT_PORT", str(srv.port))
    monkeypatch.setenv("WIKI_BACKUP_DIR", str(tmp_path / "no-such-mount"))   # the folder is never used
    yield exp
    srv.close()


def test_form_is_checked_and_nothing_saved_when_wrong(client, con, nas):
    r = client.post("/settings/backups", data={**FORM, "export": "tank", "uid": "-1", "keep_days": "0"})
    assert r.status_code == 422
    assert "Not saved" in r.text and "Export path" in r.text and "User id" in r.text and "Keep for" in r.text
    assert backup.place(con)["mode"] == "folder"


def test_test_button_writes_nothing_and_saves_nothing(client, con, nas):
    r = client.post("/settings/backups", data={**FORM, "action": "test"})
    assert r.status_code == 200 and 'notice ok' in r.text, r.text
    assert backup.place(con)["mode"] == "folder"
    assert [p.name for p in nas.rglob("*") if p.is_file()] == []


def test_nightly_backup_goes_to_the_export_and_can_be_fetched_back(client, con, nas, tmp_path):
    save(client, "Garden", "Tomatoes and basil")
    r = client.post("/settings/backups", data={**FORM, "action": "save"})
    assert r.status_code == 303 and backup.place(con)["mode"] == "nfs"
    assert "127.0.0.1:/mnt/tank/backups/wiki" in client.get("/settings").text

    assert cli.main(["backup"]) == 0                          # what wiki-backup.service runs
    folders = [p for p in (nas / "wiki").iterdir()]
    assert len(folders) == 1 and folders[0].name.startswith("wiki-")
    assert [p.name for p in folders[0].iterdir()] == ["wiki-backup.tar.gz"]
    assert not list(nas.rglob("*.tmp"))
    assert "Working" in client.get("/settings/backups").text

    page = client.get("/settings/backups?show=1").text
    assert folders[0].name in page
    r = client.get(f"/settings/backups/nfs/{folders[0].name}")
    assert r.status_code == 200 and r.headers["content-type"] == "application/gzip"
    with tarfile.open(fileobj=io.BytesIO(r.content)) as tar:
        assert {"MANIFEST.json", "wiki.db"} <= set(tar.getnames())
        blob = tar.extractfile("wiki.db").read()
    assert b"Tomatoes and basil" in blob

    # and `wiki import` takes it
    f = tmp_path / "back.tar.gz"
    f.write_bytes(r.content)
    assert cli.main(["import", "--replace", str(f)]) == 0


def test_back_up_now_and_old_folders_are_removed(client, con, nas):
    client.post("/settings/backups", data={**FORM, "keep_days": "7"})
    old = nas / "wiki" / "wiki-2020-01-01_00-00-00+0000"
    old.mkdir(parents=True)
    (old / "wiki-backup.tar.gz").write_bytes(b"x")
    other = nas / "wiki" / "notes"
    other.mkdir()
    r = client.post("/settings/backups/run")
    assert r.status_code == 200 and "Backed up to 127.0.0.1:/mnt/tank/backups/wiki/wiki-" in r.text
    names = sorted(p.name for p in (nas / "wiki").iterdir())
    assert "wiki-2020-01-01_00-00-00+0000" not in names and "notes" in names and len(names) == 2


def test_unreachable_export_is_said_plainly(client, con, nas, monkeypatch):
    client.post("/settings/backups", data=FORM)
    monkeypatch.setenv("NFS_CLIENT_PORT", "1")               # nothing listens there
    assert cli.main(["backup"]) == 1
    assert "Failed" in client.get("/settings").text
    page = client.get("/settings/backups?show=1").text
    assert 'notice error' in page


def test_only_backup_folders_can_be_fetched(client, con, nas):
    client.post("/settings/backups", data=FORM)
    for name in ("notes", ".wiki-2026-01-01_00-00-00+0000.tmp", "dms-2026-01-01_00-00-00+0000"):
        assert client.get(f"/settings/backups/nfs/{name}").status_code == 404


def test_signed_out_cannot_see_or_change_it(anon, con, nas):
    assert anon.get("/settings/backups").status_code == 303
    assert anon.post("/settings/backups", data=FORM).status_code == 401
    assert backup.place(con)["mode"] == "folder"


def test_back_to_the_folder_keeps_the_export_typed_in(client, con, nas):
    client.post("/settings/backups", data=FORM)
    client.post("/settings/backups", data={**FORM, "mode": "folder"})
    p = backup.place(con)
    assert p["mode"] == "folder" and p["server"] == "127.0.0.1" and p["uid"] == 3000
    assert "does not exist, so no backups are being made" in client.get("/settings/backups").text
