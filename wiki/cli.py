"""The `wiki` command."""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from . import __version__, auth
from .db import connect, migrate


def cmd_migrate(args) -> int:
    con = connect()
    applied = migrate(con)
    print("Database is up to date." if not applied else "Applied: " + ", ".join(applied))
    return 0


def cmd_set_password(args) -> int:
    con = connect()
    migrate(con)
    if args.if_unset and auth.has_password(con):
        return 0        # first boot run again: keep the password there is
    if args.generate:
        password = auth.generate_password()
    else:
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Again: "):
            print("The two passwords are not the same.", file=sys.stderr)
            return 1
        if len(password) < auth.MIN_PASSWORD:
            print(f"Use at least {auth.MIN_PASSWORD} characters.", file=sys.stderr)
            return 1
    auth.set_password(con, password, must_change=args.must_change or args.generate)
    con.execute("DELETE FROM sessions")
    con.commit()
    if args.generate:
        # Printed once, for first boot to put in a root-only file.
        print(password)
    else:
        print("Password set. Every device has been logged out.")
    return 0


def _as_service_user() -> None:
    """Run as root, a command would leave root-owned files in the data
    directory that the service cannot write. Become the wiki user first."""
    if os.geteuid() != 0:
        return
    import pwd
    try:
        user = pwd.getpwnam("wiki")
    except KeyError:
        return
    os.setgroups([user.pw_gid])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.environ["HOME"] = user.pw_dir


def admin_password_file() -> str:
    return os.environ.get("WIKI_ADMIN_PASSWORD_FILE", "/root/wiki-admin-password")


def cmd_reset_admin_password(args) -> int:
    """A new generated password, which must be changed at the next sign-in.
    Run as root (pct exec <ctid> -- wiki reset-admin-password), it also goes
    into the root-only file first boot wrote, so it can be read again."""
    password = auth.generate_password()
    if os.geteuid() == 0:
        try:
            fd = os.open(admin_password_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(password + "\n")
            os.chmod(admin_password_file(), 0o600)
        except OSError:
            pass
    _as_service_user()
    con = connect()
    migrate(con)
    auth.set_password(con, password, must_change=True)
    con.execute("DELETE FROM sessions")
    con.commit()
    print("Every device is signed out. Sign in with this password; the wiki then asks you to choose your own:")
    print()
    print("    " + password)
    print()
    return 0


def cmd_backup(args) -> int:
    from . import backup
    _as_service_user()
    try:
        print(f"Backed up to {backup.run()}")
    except backup.BackupError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def cmd_export(args) -> int:
    from pathlib import Path
    from . import backup
    try:
        print(f"Wrote {backup.write_archive(Path(args.file).resolve())}")
        print("It holds the pages, recipes and media. It holds no password for outside"
              " services: no DMS token, no API key.")
    except (backup.BackupError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def cmd_import(args) -> int:
    from pathlib import Path
    from . import backup
    archive = Path(args.file).resolve()
    _as_service_user()
    try:
        backup.restore(archive, replace=args.replace)
    except (backup.BackupError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 1
    migrate(connect())
    print("Imported. Start the wiki again: systemctl start wiki wiki-worker")
    return 0


def cmd_snapshot(args) -> int:
    """For the updater: a copy of the database it can put back."""
    from pathlib import Path
    from . import backup
    _as_service_user()
    backup.snapshot_db(Path(args.file))
    return 0


def cmd_doctor(args) -> int:
    from . import status
    _as_service_user()
    con = connect()
    migrate(con)
    r = status.report(con)
    bad = 0

    def line(ok: bool | None, text: str) -> None:
        nonlocal bad
        bad += ok is False
        print(("ok    " if ok else "note  " if ok is None else "FAIL  ") + text)

    line(True, f"wiki {r['version']}: {r['pages']} pages, {r['recipes']} recipes")
    line(r["data_writable"], f"data directory {r['data_dir']} is writable")
    line(r["media_writable"], f"media folder {r['media_dir']} "
         + ("is writable" if r["media_writable"] else "is missing or cannot be written"))
    free = r["free_data"]
    if free is not None:
        line(False if free < 200e6 else None if free < 1e9 else True,
             f"free space for data: {free / 1e9:.1f} GB" + (" (running low)" if free < 1e9 else ""))
    line(None if not r["api_key_set"] else True,
         "the Claude API key is set" if r["api_key_set"] else
         "no Claude API key: recipe photos cannot be read (typing them in works). Add one on the Settings page")
    over = r["spent"] >= r["cap"]
    line(None if over else True,
         f"recipe reading: {r['queue']} waiting to be read; spent ${r['spent']:.2f} of"
         f" ${r['cap']:.2f} this month" + (" (cap reached: imports wait until next month)" if over else ""))
    if r["backup_problem"]:
        line(False, r["backup_problem"])
    else:
        last = r["backup_last"]
        line(last.get("ok", None), f"backups go to {r['backup_dir']}; last: "
             + (f"{last['message']} ({last['at']})" if last else "none yet"))
        if r["backup_mode"] == "nfs":
            line(None, "the NFS export is checked by Test on Settings → Backups")
        else:
            mine = r["backup_owner"].split(":")[0] == str(r["uid"])
            line(True if mine else None, f"{r['backup_dir']} is a mount owned by {r['backup_owner']}"
                 + ("" if mine else f" (the wiki runs as {r['uid']}; it can write there all the same)"))
            if r["free_backup"] is not None:
                line(None if r["free_backup"] < 1e9 else True,
                     f"free space for backups: {r['free_backup'] / 1e9:.1f} GB")
    if r["ca_fingerprint"]:
        line(True, "certificate authority SHA-256 fingerprint:")
        print("        " + r["ca_fingerprint"])
        line(bool(r["tls_names"]), "certificate names: " + (", ".join(r["tls_names"]) or "none"))
        exp = r["ca_expires"]
        if exp:
            from datetime import datetime, timezone
            days = (exp - datetime.now(timezone.utc)).days
            line(False if days < 0 else None if days < 90 else True,
                 f"root certificate valid until {exp:%Y-%m-%d} ({days} days); the site's own"
                 " certificate is renewed by Caddy by itself")
    else:
        line(None, "no certificate authority found (expected outside the container)")
    from .docwiki import connection, mirror
    cfg = connection.config()
    if cfg is None:
        line(None, "DMS is not connected (wiki connect, or Settings in the browser)")
    else:
        try:
            st = connection.status(con, max_age=0, deep=True)
        except connection.Unavailable as e:
            p = e.problem
            line(None if p.kind == "unreachable" else True, f"DMS at {cfg.url}: " +
                 ("could not be reached" if p.kind == "unreachable" else "reachable"))
            if p.kind == "certificate":
                line(False, "DMS's certificate is NOT trusted. Check in order:")
                for n, cause in enumerate(p.causes, 1):
                    print(f"        {n}. " + cause.replace("`", ""))
            elif p.kind == "token":
                line(True, "DMS's certificate is trusted")
                line(False, "DMS rejected the token: create a new one there and connect again")
            elif p.kind != "unreachable":
                line(False, f"{p.title}: {p.message}".replace("`", ""))
        else:
            line(True, f"DMS at {cfg.url}: reachable, certificate trusted, token accepted"
                       f" (DMS {st.get('version')}, API {st.get('api_version')})")
            nas = st.get("nas") or {}
            line(True if nas.get("ok") else None, "DMS's storage (NAS): " +
                 ("available" if nas.get("ok") else f"away ({nas.get('reason', '')}): scans wait, text and search work"))
            changed = connection.root_changed(st)
            if changed:
                line(False, changed.replace("`", ""))
        sync = mirror.last_sync(con)
        line(None if not sync else sync.get("ok"), "list of documents: " + (
            f"{mirror.count(con)} known, last brought up to date {sync.get('last_ok') or 'never'}"
            + ("" if sync.get("ok", True) else f"; the last try failed: {sync.get('message')}")))
    up = r["update"]
    line(None if not up else up.get("state") != "error",
         "updates: " + (up.get("message") or "never checked"))
    return 1 if bad else 0


def _print_problem(problem) -> None:
    print(f"{problem.title}.", file=sys.stderr)
    print(problem.message.replace("`", ""), file=sys.stderr)
    for n, cause in enumerate(problem.causes, 1):
        print(f"  {n}. " + cause.replace("`", ""), file=sys.stderr)


def cmd_connect(args) -> int:
    """Address, DMS's root certificate confirmed by its fingerprint, token,
    then its status. Nothing is saved unless every step worked."""
    import getpass
    from .docwiki import connection, mirror
    from .status import fingerprint
    _as_service_user()
    con = connect()
    migrate(con)
    try:
        url = connection.normalise_address(args.address or input("DMS's address (https://...): "))
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"Fetching DMS's root certificate from {connection.root_url(url)} ...")
    try:
        pem = connection.fetch_root(url)
    except connection.Unavailable as e:
        _print_problem(e.problem)
        return 1
    print("\nIts SHA-256 fingerprint is:\n\n    " + fingerprint(pem) + "\n")
    print("Fetched this way it proves nothing yet. On the DMS machine's console run")
    print("    dms doctor")
    print("and compare the fingerprint it shows with the one above, character by character.")
    if input('Type "yes" if they are the same: ').strip().lower() != "yes":
        print("Not confirmed. Nothing was trusted or saved.", file=sys.stderr)
        return 1
    print(f"\nNow the token. Create it on the DMS machine with:\n    {connection.TOKEN_COMMAND}")
    token = getpass.getpass("Token (not shown as you type or paste): ")
    try:
        st = connection.connect(con, url, pem, token)
    except connection.Unavailable as e:
        _print_problem(e.problem)
        print("Nothing was saved.", file=sys.stderr)
        return 1
    nas = st.get("nas") or {}
    print(f"\nConnected to {url}: DMS {st.get('version')}, API {st.get('api_version')}.")
    print("Storage (NAS): " + ("available" if nas.get("ok") else f"away ({nas.get('reason', '')})"))
    print(f"Documents: {(st.get('documents') or {}).get('done', 0)} done.")
    r = mirror.sync(con)
    print("List of documents: " + r["message"] + ".")
    return 0


def cmd_sync(args) -> int:
    from .docwiki import connection, mirror
    _as_service_user()
    con = connect()
    migrate(con)
    if connection.config() is None:
        print("DMS is not connected: nothing to do.")
        return 0
    r = mirror.sync(con)
    print(("ok: " if r["ok"] else "not done: ") + r["message"])
    return 0 if r["ok"] or r["kind"] in ("later", "unreachable") else 1


def cmd_serve(args) -> int:
    import uvicorn
    migrate(connect())
    if args.dev:
        os.environ["WIKI_DEV"] = "1"
    uvicorn.run("wiki.main:app", host=args.host, port=args.port,
                proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    return 0


def cmd_worker(args) -> int:
    from . import worker
    worker.main()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wiki", description="Personal wiki")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="create or update the database").set_defaults(fn=cmd_migrate)

    p = sub.add_parser("set-password", help="set the login password")
    p.add_argument("--generate", action="store_true",
                   help="make a random one, print it, and force a change at first login")
    p.add_argument("--must-change", action="store_true",
                   help="force a change at the next login")
    p.add_argument("--if-unset", action="store_true",
                   help="do nothing when a password is already set (first boot)")
    p.set_defaults(fn=cmd_set_password)

    sub.add_parser("reset-admin-password",
                   help="make a new generated password (printed, and in /root/wiki-admin-password); the next sign-in asks for your own"
                   ).set_defaults(fn=cmd_reset_admin_password)

    sub.add_parser("backup", help="back up the database and media to the place chosen on Settings → Backups"
                   ).set_defaults(fn=cmd_backup)
    p = sub.add_parser("export", help="write everything to one file")
    p.add_argument("file")
    p.set_defaults(fn=cmd_export)
    p = sub.add_parser("import", help="restore from a backup or export file (stop the wiki first)")
    p.add_argument("file")
    p.add_argument("--replace", action="store_true", help="overwrite what is here")
    p.set_defaults(fn=cmd_import)
    p = sub.add_parser("snapshot", help=argparse.SUPPRESS)
    p.add_argument("file")
    p.set_defaults(fn=cmd_snapshot)
    sub.add_parser("doctor", help="check this installation").set_defaults(fn=cmd_doctor)
    p = sub.add_parser("connect", help="link DMS: address, certificate fingerprint, token")
    p.add_argument("address", nargs="?", default="", help="https://<DMS's name>")
    p.set_defaults(fn=cmd_connect)
    sub.add_parser("sync", help="bring the list of DMS documents up to date now"
                   ).set_defaults(fn=cmd_sync)

    p = sub.add_parser("serve", help="run the web server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--dev", action="store_true",
                   help="plain http on this machine: cookies without the Secure flag")
    p.set_defaults(fn=cmd_serve)

    sub.add_parser("worker", help="run queued jobs (recipe reading)").set_defaults(fn=cmd_worker)

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
