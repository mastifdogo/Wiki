"""The root updater (deploy/wiki-update), run in a scratch directory against a
stand-in for GitHub: a local server with the same two addresses the updater
uses (/releases/latest redirecting to a tag, and /releases/download/...)."""
import gzip
import hashlib
import io
import json
import os
import subprocess
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
UPDATER = REPO / "deploy" / "wiki-update"
LOCK = (REPO / "deploy" / "look.lock").read_text()
GOOD_TOKEN = "github_pat_" + "a" * 40
ARCH = subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True
                      ).stdout.strip() or "amd64"


def release(version: str, look: str = "kept") -> bytes:
    """A release whose installer just records the version and look lock it
    installed. Its wheel and deploy/ hold the locked files as they are in this
    repository. look="changed": app.css and the lock both change (a new look);
    look="forged": app.css changes but the lock doesn't."""
    name = f"wiki-{version}-linux-{ARCH}"
    install = ('#!/bin/sh\nset -eu\n[ ! -e "$WIKI_UPDATE_ROOT/break-install" ] || exit 1\n'
               'here="$(dirname "$0")/.."\n'
               'cp "$here/VERSION" "$WIKI_UPDATE_ROOT/usr/local/lib/wiki/VERSION"\n'
               'cp "$here/look.lock" "$WIKI_UPDATE_ROOT/usr/local/lib/wiki/look.lock"\n').encode()
    lock = LOCK
    files = {}
    for line in LOCK.splitlines():
        path = line.split("  ", 1)[1]
        files[path] = (REPO / path).read_bytes()
    if look in ("changed", "forged"):
        files["wiki/static/app.css"] += b"\nbody { background: hotpink; }\n"
    if look == "changed":
        new = hashlib.sha256(files["wiki/static/app.css"]).hexdigest()
        lock = "".join(f"{new}  {ln.split('  ', 1)[1]}\n" if ln.endswith("  wiki/static/app.css")
                       else ln + "\n" for ln in LOCK.splitlines())
    whl = io.BytesIO()
    with zipfile.ZipFile(whl, "w") as z:
        for path, data in files.items():
            if not path.startswith("deploy/"):
                # A fixed date: the stand-in builds the tarball once for
                # SHA256SUMS and again for the download, and both must match.
                z.writestr(zipfile.ZipInfo(path, date_time=(2020, 1, 1, 0, 0, 0)), data)
    entries = [(f"{name}/VERSION", version.encode() + b"\n"),
               (f"{name}/deploy/install.sh", install),
               (f"{name}/look.lock", lock.encode()),
               (f"{name}/wheels/wiki-{version[1:]}-py3-none-any.whl", whl.getvalue())]
    entries += [(f"{name}/{p}", d) for p, d in files.items() if p.startswith("deploy/")]
    buf = io.BytesIO()
    # mtime=0 for the same reason: built twice, it must come out the same.
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for path, data in entries:
            info = tarfile.TarInfo(path)
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Hub:
    def __init__(self):
        self.latest = "v1.1.0"
        self.tamper = False
        self.look = "kept"
        self.health = True
        self.private = False     # like a private repository: only the API, only with GOOD_TOKEN
        self.leaks = []          # downloads that reached the signed address with a token
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                if self.path.startswith("/api/"):
                    return self.api(auth)
                if self.path.startswith("/signed/"):
                    if auth:
                        hub.leaks.append(self.path)
                    self.path = f"/me/wiki/releases/download/{hub.latest}/" + self.path[len("/signed/"):]
                elif hub.private and self.path.startswith("/me/"):
                    self.send_response(404)
                    self.end_headers()
                    return
                if self.path == "/healthz":
                    self.send_response(200 if hub.health else 503)
                    self.end_headers()
                    return
                if self.path == "/me/wiki/releases/latest":
                    self.send_response(302)
                    self.send_header("Location", f"/me/wiki/releases/tag/{hub.latest}")
                    self.end_headers()
                    return
                prefix = f"/me/wiki/releases/download/{hub.latest}/"
                body = None
                if self.path.startswith(prefix):
                    tarball = release(hub.latest, hub.look)
                    name = f"wiki-{hub.latest}-linux-{ARCH}.tar.gz"
                    if self.path == prefix + "SHA256SUMS":
                        body = f"{hashlib.sha256(tarball).hexdigest()}  {name}\n".encode()
                    elif self.path == prefix + name:
                        body = tarball + (b"x" if hub.tamper else b"")
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            def api(self, auth):
                # A stand-in for api.github.com: the good token or nothing.
                if auth != f"Bearer {GOOD_TOKEN}":
                    self.send_response(401 if auth else 404)
                    self.end_headers()
                    return
                names = [f"wiki-{hub.latest}-linux-{ARCH}.tar.gz", "SHA256SUMS"]
                if self.path == "/api/repos/me/wiki/releases/latest":
                    body = json.dumps({"tag_name": hub.latest,
                                       "assets": [{"id": i + 1, "name": n} for i, n in enumerate(names)]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                n = self.path.rsplit("/", 1)[-1]
                if (self.path.startswith("/api/repos/me/wiki/releases/assets/") and n.isdigit()
                        and 1 <= int(n) <= len(names) and self.headers.get("Accept") == "application/octet-stream"):
                    # GitHub sends a download on to a signed address on another host.
                    self.send_response(302)
                    port = self.server.server_address[1]
                    self.send_header("Location", f"http://localhost:{port}/signed/{names[int(n) - 1]}")
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture()
def box(tmp_path):
    hub = Hub()
    root = tmp_path / "root"
    for d in ("etc/wiki", "var/lib/wiki/update-config", "var/lib/wiki/update-status",
              "usr/local/lib/wiki", "usr/local/bin", "var/cache"):
        (root / d).mkdir(parents=True)
    (root / "etc/wiki/update-repo").write_text("me/wiki\n")
    (root / "usr/local/lib/wiki/VERSION").write_text("v1.0.0\n")
    (root / "usr/local/lib/wiki/look.lock").write_text(LOCK)
    (root / "var/lib/wiki/wiki.db").write_text("database before the update")
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "systemctl").write_text(f'#!/bin/sh\necho "$@" >>"{tmp_path}/systemctl.log"\n')
    (fake / "chgrp").write_text("#!/bin/sh\nexit 0\n")
    # Stands in for `wiki snapshot FILE`.
    (root / "usr/local/bin/wiki").write_text(
        f'#!/bin/sh\n[ "$1" = snapshot ] && cp "{root}/var/lib/wiki/wiki.db" "$2"\n')
    for f in (fake / "systemctl", fake / "chgrp", root / "usr/local/bin/wiki"):
        f.chmod(0o755)

    def run(*args):
        env = {"PATH": f"{fake}:{os.environ['PATH']}", "WIKI_UPDATE_ROOT": str(root),
               "WIKI_UPDATE_GITHUB": hub.url, "WIKI_UPDATE_API": hub.url + "/api", "WIKI_UPDATE_HEALTH_URL": hub.url + "/healthz",
               "WIKI_UPDATE_HEALTH_TRIES": "1", "no_proxy": "127.0.0.1,localhost", "NO_PROXY": "127.0.0.1,localhost"}
        return subprocess.run(["sh", str(UPDATER), *args], env=env, capture_output=True, text=True)

    def status():
        f = root / "var/lib/wiki/update-status/status.json"
        return json.loads(f.read_text()) if f.exists() else None

    box = type("Box", (), {})()
    box.hub, box.root, box.run, box.status = hub, root, run, status
    box.cfg = root / "var/lib/wiki/update-config"
    box.version = lambda: (root / "usr/local/lib/wiki/VERSION").read_text().strip()
    box.systemctl = lambda: (tmp_path / "systemctl.log").read_text() if (tmp_path / "systemctl.log").exists() else ""
    yield box
    hub.server.shutdown()


def test_nothing_asked_means_nothing_done(box):
    assert box.run().returncode == 0
    assert box.status() is None and box.version() == "v1.0.0"


def test_run_now_installs_the_newest_release_then_says_up_to_date(box):
    (box.cfg / "run-now").touch()
    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (box.cfg / "run-now").exists()                 # the request is gone
    assert box.version() == "v1.1.0"
    st = box.status()
    assert st["state"] == "ok" and "Installed v1.1.0 (was v1.0.0)" in st["message"]
    assert "restart wiki.service" in box.systemctl()
    assert not (box.root / "var/lib/wiki/pre-update.db").exists()
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 0
    assert "Up to date (v1.1.0)" in box.status()["message"]


def test_a_version_that_does_not_start_is_rolled_back_with_its_database(box):
    box.hub.health = False
    (box.cfg / "run-now").touch()
    db = box.root / "var/lib/wiki/wiki.db"
    r = box.run()
    assert r.returncode == 1
    assert box.version() == "v1.0.0"
    st = box.status()
    assert st["state"] == "error" and "did not start correctly; v1.0.0 was put back" in st["message"]
    assert db.read_text() == "database before the update"
    assert not (box.cfg / "run-now").exists()                 # not retried in a loop


def test_a_failing_installer_is_rolled_back(box):
    (box.root / "break-install").touch()
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 1
    assert box.version() == "v1.0.0" and "installer of v1.1.0 failed" in box.status()["message"]


def test_an_altered_download_fails_the_checksum(box):
    box.hub.tamper = True
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 1
    assert box.version() == "v1.0.0" and "checksum mismatch" in box.status()["message"]
    assert "restart" not in box.systemctl()


def test_auto_counts_only_as_the_exact_word_and_once_a_day(box):
    (box.cfg / "auto").write_text("yes please")
    assert box.run().returncode == 0 and box.status() is None
    (box.cfg / "auto").write_text("on")
    assert box.run().returncode == 0 and box.version() == "v1.1.0"
    box.hub.latest = "v1.2.0"
    assert box.run().returncode == 0 and box.version() == "v1.1.0"   # already checked today


def test_an_invalid_repository_or_tag_is_refused(box):
    (box.root / "etc/wiki/update-repo").write_text("me/wiki; rm -rf /\n")
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 1 and "no valid repository" in box.status()["message"]
    (box.root / "etc/wiki/update-repo").write_text("me/wiki\n")
    box.hub.latest = "v9;reboot"
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 1 and "no published release" in box.status()["message"]
    assert box.version() == "v1.0.0"


def test_a_prerelease_style_older_version_is_not_installed(box):
    box.hub.latest = "v0.9.0"
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 0 and box.version() == "v1.0.0"


def test_a_release_that_changes_the_look_is_refused(box):
    box.hub.look = "changed"
    (box.cfg / "run-now").touch()
    r = box.run()
    assert r.returncode == 1
    assert box.version() == "v1.0.0"
    st = box.status()
    assert st["state"] == "error"
    assert "only change the admin pages" in st["message"] and "wiki-update --accept-look" in st["message"]
    assert (box.root / "usr/local/lib/wiki/look.lock").read_text() == LOCK
    assert "restart" not in box.systemctl()


def test_root_can_accept_a_new_look(box):
    box.hub.look = "changed"
    r = box.run("--accept-look")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.version() == "v1.1.0"
    assert (box.root / "usr/local/lib/wiki/look.lock").read_text() != LOCK


def test_a_release_whose_files_do_not_match_its_lock_is_refused(box):
    box.hub.look = "forged"
    r = box.run("--accept-look")                               # not even when accepted
    assert r.returncode == 1
    assert box.version() == "v1.0.0" and "do not match its look.lock" in box.status()["message"]


def test_a_container_from_before_the_lock_takes_the_first_locked_release(box):
    (box.root / "usr/local/lib/wiki/look.lock").unlink()
    (box.cfg / "run-now").touch()
    assert box.run().returncode == 0 and box.version() == "v1.1.0"
    assert (box.root / "usr/local/lib/wiki/look.lock").read_text() == LOCK


def test_an_unknown_argument_is_refused(box):
    assert box.run("--force").returncode == 2 and box.version() == "v1.0.0"


def test_a_private_repository_needs_the_token_saved_on_the_page(box):
    box.hub.private = True
    (box.cfg / "run-now").touch()
    assert box.run().returncode != 0
    st = box.status()
    assert "private" in st["message"] and "Updates page" in st["message"] and st["token"] == "none"
    assert box.version() == "v1.0.0"

    (box.cfg / "github-token").write_text(GOOD_TOKEN + "\n")
    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (box.cfg / "github-token").exists()
    token = box.root / "etc/wiki/github-token"
    assert token.read_text().strip() == GOOD_TOKEN and token.stat().st_mode & 0o777 == 0o600
    st = box.status()
    assert box.version() == "v1.1.0" and st["token"] == "saved"
    assert st["message"].startswith("GitHub token saved. Installed v1.1.0")
    assert GOOD_TOKEN not in r.stdout + r.stderr + json.dumps(st)
    assert box.hub.leaks == [] and not (box.root / "var/cache/wiki-update/.auth").exists()

    (box.cfg / "github-token").write_text("clear\n")
    box.run()
    assert not token.exists() and box.status()["token"] == "none"


def test_a_refused_or_malformed_token_or_a_link_is_reported_and_not_kept(box):
    box.hub.private = True
    token = box.root / "etc/wiki/github-token"
    token.write_text("ghp_" + "b" * 36 + "\n")
    (box.cfg / "run-now").touch()
    assert box.run().returncode != 0
    assert "refused the saved token" in box.status()["message"]
    token.unlink()
    for junk in ("not a token", "short", "github_pat_aaaaaaaaaaaaaaaaaaaaaaaa;id"):
        (box.cfg / "github-token").write_text(junk)
        box.run()
        assert not token.exists() and "was not saved" in box.status()["message"]
    (box.cfg / "github-token").symlink_to(box.root / "etc/wiki/update-repo")
    box.run()
    assert not token.exists() and not (box.cfg / "github-token").is_symlink()
