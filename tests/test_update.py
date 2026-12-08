"""The root updater (deploy/wiki-update), run in a scratch directory against a
stand-in for GitHub: a local server with the same two addresses the updater
uses (/releases/latest redirecting to a tag, and /releases/download/...)."""
import hashlib
import io
import json
import os
import subprocess
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

UPDATER = Path(__file__).parent.parent / "deploy" / "wiki-update"
ARCH = subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True
                      ).stdout.strip() or "amd64"


def release(version: str) -> bytes:
    """A release whose installer just records the version it installed."""
    name = f"wiki-{version}-linux-{ARCH}"
    install = ('#!/bin/sh\nset -eu\n[ ! -e "$WIKI_UPDATE_ROOT/break-install" ] || exit 1\n'
               'cp "$(dirname "$0")/../VERSION" "$WIKI_UPDATE_ROOT/usr/local/lib/wiki/VERSION"\n').encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, data in ((f"{name}/VERSION", version.encode() + b"\n"),
                           (f"{name}/deploy/install.sh", install)):
            info = tarfile.TarInfo(path)
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Hub:
    def __init__(self):
        self.latest = "v1.1.0"
        self.tamper = False
        self.health = True
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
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
                    tarball = release(hub.latest)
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

    def run():
        env = {"PATH": f"{fake}:{os.environ['PATH']}", "WIKI_UPDATE_ROOT": str(root),
               "WIKI_UPDATE_GITHUB": hub.url, "WIKI_UPDATE_HEALTH_URL": hub.url + "/healthz",
               "WIKI_UPDATE_HEALTH_TRIES": "1", "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}
        return subprocess.run(["sh", str(UPDATER)], env=env, capture_output=True, text=True)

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
