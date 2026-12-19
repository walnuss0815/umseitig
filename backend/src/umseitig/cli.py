import argparse
import getpass
import os
import sys

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.auth.local_login import set_local_login
from umseitig.auth.passwords import (
    PASSWORD_MIN,
    hash_password,
    normalise_username,
    valid_username,
)
from umseitig.auth.sessions import end_user_sessions
from umseitig.auth.setup import create_first_admin
from umseitig.config import get_settings
from umseitig.db import make_engine, migrate
from umseitig.jobs.worker import run_worker
from umseitig.models import User
from umseitig.serve import serve


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def read_password() -> str | None:
    """From UMSEITIG_ADMIN_PASSWORD or asked for twice; None after printing why it is unusable."""
    password = os.environ.get("UMSEITIG_ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            fail("Passwords do not match.")
            return None
    if len(password) < PASSWORD_MIN:
        fail(f"Password must have at least {PASSWORD_MIN} characters.")
        return None
    return password


def create_admin(username: str, display_name: str, language: str, force: bool = False) -> int:
    username = normalise_username(username)
    if not valid_username(username):
        return fail("Invalid username: use 1-32 characters from a-z, 0-9, _ and -.")
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= 100:
        return fail("Display name must have 1-100 characters.")
    password = read_password()
    if password is None:
        return 1
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db:
            user = (
                add_local_admin(db, username, display_name, password, language)
                if force
                else create_first_admin(db, username, display_name, password, language)
            )
            if user is None:
                db.rollback()
            else:
                db.commit()
    finally:
        engine.dispose()
    if user is None and force:
        return fail(f"The username {username} is taken.")
    if user is None:
        return fail("Users already exist; create-admin only works on an empty database.")
    print(f"Created admin {username}.")
    return 0


def add_local_admin(
    db: Session, username: str, display_name: str, password: str, language: str
) -> User | None:
    user = User(
        username=username,
        display_name=display_name,
        password_hash=hash_password(password),
        role="admin",
        language=language,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        return None
    return user


def reset_password(username: str) -> int:
    username = normalise_username(username)
    password = read_password()
    if password is None:
        return 1
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db:
            user = db.scalars(select(User).where(User.username == username)).first()
            if user is None:
                return fail(f"No user {username}.")
            if user.oidc_subject is not None:
                return fail(f"{username} signs in with OIDC and has no password.")
            user.password_hash = hash_password(password)
            end_user_sessions(db, user.id)
            db.commit()
    finally:
        engine.dispose()
    print(f"Password of {username} changed; their sessions ended.")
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
    reset = admin_tools.add_parser("reset-password")
    reset.add_argument("username")
    forced = admin_tools.add_parser("create-admin")
    forced.add_argument("--username", required=True)
    forced.add_argument("--display-name", required=True)
    forced.add_argument("--language", choices=["de", "en"], default="en")
    forced.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "migrate":
        migrate(get_settings().database_url)
        return 0
    if args.command == "create-admin":
        return create_admin(args.username, args.display_name, args.language)
    if args.command == "admin":
        if args.admin_command == "reset-password":
            return reset_password(args.username)
        if args.admin_command == "create-admin":
            return create_admin(args.username, args.display_name, args.language, args.force)
        return enable_local_login()
    if args.command == "worker":
        run_worker(get_settings(), watch_folders=True)
        return 0
    serve(get_settings(), host=args.host, port=args.port, with_worker=not args.no_worker)
    return 0
