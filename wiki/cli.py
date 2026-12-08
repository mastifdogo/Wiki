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


def cmd_reset_admin_password(args) -> int:
    _as_service_user()
    con = connect()
    migrate(con)
    auth.clear_password(con)
    print("The password is removed and every device is signed out.")
    print("Open the wiki in a browser now and choose a new password.")
    return 0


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
    p.set_defaults(fn=cmd_set_password)

    sub.add_parser("reset-admin-password",
                   help="forget the password; the web page then asks for a new one"
                   ).set_defaults(fn=cmd_reset_admin_password)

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
