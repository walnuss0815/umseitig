import argparse
import getpass
import logging
import os
import signal
import sys
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from umseitig.config import Settings, get_settings
from umseitig.db import make_engine, migrate

if TYPE_CHECKING:
    from umseitig.models import User

# The commands import what they need inside their branch: `worker --check-heartbeat` runs as an
# exec probe every few seconds and must not load the app, the worker or the image libraries.


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def read_password() -> str | None:
    """From UMSEITIG_ADMIN_PASSWORD or asked for twice; None after printing why it is unusable."""
    from umseitig.auth.passwords import PASSWORD_MIN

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
    from umseitig.auth.passwords import normalise_username, valid_username
    from umseitig.auth.setup import create_first_admin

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
    if user is not None:
        from umseitig.imports.watcher import ensure_user_folder

        ensure_user_folder(get_settings(), username)
    if user is None and force:
        return fail(f"The username {username} is taken.")
    if user is None:
        return fail("Users already exist; create-admin only works on an empty database.")
    print(f"Created admin {username}.")
    return 0


def add_local_admin(
    db: Session, username: str, display_name: str, password: str, language: str
) -> User | None:
    from umseitig.auth.passwords import hash_password
    from umseitig.models import User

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
    from sqlalchemy import select

    from umseitig.auth.passwords import hash_password, normalise_username
    from umseitig.auth.sessions import end_user_sessions
    from umseitig.models import User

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
    from umseitig.auth.local_login import set_local_login

    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db:
            set_local_login(db, True, None)
            db.commit()
    finally:
        engine.dispose()
    print("Local login is enabled.")
    return 0


def check_heartbeat(settings: Settings) -> int:
    """Exit code for an exec liveness probe: 0 if a worker on this host has a fresh heartbeat."""
    from umseitig.db import check_migrations, is_ahead_of_head
    from umseitig.jobs import heartbeat

    engine = make_engine(settings.database_url)
    try:
        if not check_migrations(engine):
            if is_ahead_of_head(engine):
                return fail("The database is newer than this image; the worker cannot start.")
            return 0  # behind: the worker waits for the migrations and has not started beating yet
        alive = heartbeat.host_is_alive(engine, datetime.now(UTC))
    except SQLAlchemyError as error:
        return fail(f"Cannot read the worker heartbeat: {type(error).__name__}")
    finally:
        engine.dispose()
    return 0 if alive else fail("No fresh worker heartbeat for this host.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="umseitig")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve")
    serve_parser.add_argument("--no-worker", action="store_true")
    serve_parser.add_argument("--host", default="0.0.0.0")  # noqa: S104
    serve_parser.add_argument("--port", type=int, default=8080)
    worker_parser = sub.add_parser("worker")
    worker_parser.add_argument("--check-heartbeat", action="store_true")
    sub.add_parser("migrate")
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
    settings = get_settings()
    if args.command == "worker" and args.check_heartbeat:
        return check_heartbeat(settings)
    if (args.command == "worker" or args.no_worker) and make_url(
        settings.database_url
    ).get_backend_name() == "sqlite":
        print(
            "Running the app and the worker separately needs PostgreSQL: "
            "SQLite cannot be shared by two processes in different containers. "
            "Set UMSEITIG_DATABASE_URL, or run `umseitig serve` for both in one container.",
            file=sys.stderr,
        )
        return 2
    if args.command == "worker":
        logging.basicConfig(level=logging.INFO)
        # stops after the current job; a job that outlives the grace period is retried after
        # its lease expires
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        # nothing touches the database before it is at head (the server may still be migrating)
        from umseitig.db import wait_for_head
        from umseitig.jobs.worker import run_worker

        if wait_for_head(settings.database_url, sleep=stop.wait, stop=stop):
            run_worker(settings, stop=stop, watch_folders=True)
        return 0
    from umseitig.serve import serve

    serve(settings, host=args.host, port=args.port, with_worker=not args.no_worker)
    return 0
