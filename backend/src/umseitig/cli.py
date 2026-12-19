import argparse
import getpass
import os
import sys

from sqlalchemy.orm import Session

from umseitig.auth.local_login import set_local_login
from umseitig.auth.passwords import PASSWORD_MIN, normalise_username, valid_username
from umseitig.auth.setup import create_first_admin
from umseitig.config import get_settings
from umseitig.db import make_engine, migrate
from umseitig.jobs.worker import run_worker
from umseitig.serve import serve


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def create_admin(username: str, display_name: str, language: str) -> int:
    username = normalise_username(username)
    if not valid_username(username):
        return fail("Invalid username: use 1-32 characters from a-z, 0-9, _ and -.")
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= 100:
        return fail("Display name must have 1-100 characters.")
    password = os.environ.get("UMSEITIG_ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            return fail("Passwords do not match.")
    if len(password) < PASSWORD_MIN:
        return fail(f"Password must have at least {PASSWORD_MIN} characters.")
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db:
            user = create_first_admin(db, username, display_name, password, language)
            if user is None:
                db.rollback()
            else:
                db.commit()
    finally:
        engine.dispose()
    if user is None:
        return fail("Users already exist; create-admin only works on an empty database.")
    print(f"Created admin {username}.")
    return 0


def enable_local_login() -> int:
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db:
            set_local_login(db, True, None)
            db.commit()
    finally:
        engine.dispose()
    print("Local login is enabled.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="umseitig")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve")
    serve_parser.add_argument("--no-worker", action="store_true")
    serve_parser.add_argument("--host", default="0.0.0.0")  # noqa: S104
    serve_parser.add_argument("--port", type=int, default=8080)
    for name in ("worker", "migrate"):
        sub.add_parser(name)
    admin = sub.add_parser("create-admin")
    admin.add_argument("--username", required=True)
    admin.add_argument("--display-name", required=True)
    admin.add_argument("--language", choices=["de", "en"], default="en")
    admin_tools = sub.add_parser("admin").add_subparsers(dest="admin_command", required=True)
    admin_tools.add_parser("enable-local-login")
    args = parser.parse_args(argv)
    if args.command == "migrate":
        migrate(get_settings().database_url)
        return 0
    if args.command == "create-admin":
        return create_admin(args.username, args.display_name, args.language)
    if args.command == "admin":
        return enable_local_login()
    if args.command == "worker":
        run_worker(get_settings(), watch_folders=True)
        return 0
    serve(get_settings(), host=args.host, port=args.port, with_worker=not args.no_worker)
    return 0
