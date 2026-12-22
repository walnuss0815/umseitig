import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from watchfiles import watch

from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.imports.folders import (
    EMPTY,
    FOLDER_ERRORS_KEY,
    GONE,
    MAIN_LABEL,
    NEVER_READABLE,
    NOT_READABLE,
    NOT_WRITABLE,
    REPEATED,
    error_code,
    user_label,
)
from umseitig.imports.importer import ERROR_DIR, _enqueue_pairing, mark_removed, move_to_error
from umseitig.jobs.locks import acquire_lock, release_lock
from umseitig.jobs.queue import Priority, enqueue
from umseitig.models import AppSetting, ImportSession, Job, SourceFile, User
from umseitig.storage.originals import sha256_file

log = logging.getLogger(__name__)

WATCHER_LOCK = "folder_watcher"
LOCK_TTL = timedelta(seconds=30)
NEVER_READY = timedelta(minutes=10)
IGNORED_SUFFIXES = (".part", ".tmp")
STABLE_PASSES = 2
FULL_SCAN = timedelta(seconds=60)  # events can be missed (a full queue, a mount), so look anyway
DEBOUNCE_MS = 500  # events of one copy arrive in bursts, they wake one scan

type Listing = dict[str, os.stat_result]


def ensure_user_folder(settings: Settings, username: str) -> None:
    """Creates `import/<username>/` as the watcher does on its next pass, so a scanner can be
    pointed at it right after the account exists. A failure is only logged: the watcher tries
    again and reports an unusable folder in the import status."""
    if username == ERROR_DIR:
        return
    try:
        (settings.import_dir / username).mkdir(exist_ok=True)
    except OSError:
        log.warning("could not create the import folder of %s", username, exc_info=True)


def _list_folder(folder: Path, label: str, errors: dict[str, str]) -> Listing | None:
    """The files to watch in a folder, or None (with the reason in `errors`) if it is unusable."""
    try:
        folder.mkdir(exist_ok=True)
        if not os.access(folder, os.W_OK | os.X_OK):
            errors[label] = NOT_WRITABLE
            return None
        files: Listing = {}
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name.lower()
                # a link could point out of the folder, and the import deletes what it reads
                if (
                    name.startswith(".")
                    or name.endswith(IGNORED_SUFFIXES)
                    or not entry.is_file(follow_symlinks=False)
                ):
                    continue
                try:
                    files[entry.path] = entry.stat()
                except FileNotFoundError:
                    continue
    except OSError:
        log.exception("cannot read folder %s", folder)
        errors[label] = NOT_READABLE
        return None
    return files


def _readable(path: str) -> bool:
    try:
        with Path(path).open("rb") as file:
            file.read(1)
    except OSError:
        return False
    return True


def _move_aside(db: Session, settings: Settings, row_id: UUID, path: Path, reason: str) -> None:
    try:
        if path.exists():
            move_to_error(settings.import_dir, path, reason)
        mark_removed(db, row_id)
    except OSError:
        log.exception("could not move %s to %s", path, ERROR_DIR)


def _is_leftover(db: Session, settings: Settings, path: str, stat: os.stat_result) -> bool:
    """True if the file is the leftover of a finished row, which is cleaned up, not re-imported.

    Only rows whose source was never removed count: once the importer or watcher has deleted or
    moved the source, a file with the same stat is one the user brought back, and a new file.
    A matching size and mtime is only a hint: an imported row must also match by checksum.
    """
    rows = db.scalars(
        select(SourceFile).where(
            SourceFile.channel == "folder",
            SourceFile.source_path == path,
            SourceFile.state.in_(("imported", "failed")),
            SourceFile.source_removed_at.is_(None),
        )
    )
    for row in rows:
        if (row.source_size, row.source_mtime) != (stat.st_size, stat.st_mtime):
            continue
        if row.state == "failed":
            _move_aside(db, settings, row.id, Path(path), row.error or "import failed")
            return True
        try:
            if row.sha256 and sha256_file(Path(path)) == row.sha256:
                log.info("%s is a leftover of an imported file, removing it", path)
                Path(path).unlink(missing_ok=True)
                mark_removed(db, row.id)
                return True
        except OSError:
            log.exception("could not clean up %s", path)
            return True
    return False


def _update_if(
    db: Session, row: SourceFile, values: dict[str, Any], *, same_file: bool = False
) -> bool:
    """Writes only if the row is still in the state we read, so neither the import job nor the
    watcher overwrites the other; `same_file` also requires the size and mtime we read."""
    conditions = [SourceFile.id == row.id, SourceFile.state == row.state]
    if same_file:
        conditions += [
            SourceFile.source_size == row.source_size,
            SourceFile.source_mtime == row.source_mtime,
        ]
    done = db.connection().execute(update(SourceFile).where(*conditions).values(**values))
    return done.rowcount == 1


def _first_sighting(
    db: Session,
    settings: Settings,
    now: datetime,
    path: str,
    stat: os.stat_result,
    user_id: UUID | None,
) -> None:
    if _is_leftover(db, settings, path, stat):
        return
    session_id = None
    if user_id is not None:
        open_session = (
            ImportSession.user_id == user_id,
            ImportSession.kind == "folder",
            ImportSession.state.in_(("active", "stopping")),
        )
        session_id = db.scalar(select(ImportSession.id).where(*open_session))
        if session_id is not None:
            # the state is checked again in the write: a session that closed meanwhile takes no file
            taken = db.connection().execute(
                update(ImportSession)
                .where(ImportSession.id == session_id, *open_session)
                .values(last_file_at=now)
            )
            if taken.rowcount != 1:
                session_id = None
    db.add(
        SourceFile(
            session_id=session_id,
            imported_by=user_id,
            channel="folder",
            original_name=Path(path).name,
            source_path=path,
            source_size=stat.st_size,
            source_mtime=stat.st_mtime,
            state="seen",
            first_seen_at=now,
            last_change_at=now,
            stable_passes=0,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # another watcher saw this file first; its row stands


def _follow(
    db: Session, settings: Settings, now: datetime, row: SourceFile, stat: os.stat_result
) -> None:
    if row.state == "ready":
        return  # the import job owns it, and re-checks the file itself
    if (stat.st_size, stat.st_mtime) != (row.source_size, row.source_mtime):
        _update_if(
            db,
            row,
            {
                "source_size": stat.st_size,
                "source_mtime": stat.st_mtime,
                "last_change_at": now,
                "stable_passes": 0,
            },
            same_file=True,
        )
        db.commit()
        return
    passes = row.stable_passes + 1
    path = str(row.source_path)
    readable = _readable(path)
    # A network share can stall a copy for longer than a few passes, so a file also has to stay
    # unchanged for a while; an empty file is a copy that has not begun.
    quiet = now - row.last_change_at >= timedelta(seconds=settings.stable_seconds)
    complete = readable and stat.st_size > 0
    if complete and passes >= STABLE_PASSES and quiet:
        if _update_if(db, row, {"state": "ready", "stable_passes": passes}, same_file=True):
            enqueue(
                db,
                "import.file",
                {"source_file_id": str(row.id)},
                priority=Priority.IMPORT,
                dedupe_key=f"import:{row.id}",
            )
    elif not complete and now - row.last_change_at >= NEVER_READY:
        reason = NEVER_READABLE if not readable else EMPTY
        failure = {"state": "failed", "error": reason, "error_code": error_code(reason)}
        if _update_if(db, row, failure, same_file=True):
            if row.session_id:
                _enqueue_pairing(db, row)
            db.commit()
            _move_aside(db, settings, row.id, Path(path), reason)
        return
    else:
        _update_if(db, row, {"stable_passes": passes}, same_file=True)
    db.commit()


def _fail_open_row(db: Session, row: SourceFile, reason: str, *, removed: bool = False) -> bool:
    values: dict[str, Any] = {"state": "failed", "error": reason, "error_code": error_code(reason)}
    if removed:
        values["source_removed_at"] = datetime.now(UTC)
    failed = _update_if(db, row, values)
    if failed and row.session_id:
        _enqueue_pairing(db, row)
    db.commit()
    return failed


def _sweep_stuck(db: Session, settings: Settings, row: SourceFile) -> None:
    """A ready row whose import job gave up would keep its session from ever finishing."""
    job_state = db.scalar(
        select(Job.state)
        .where(Job.dedupe_key == f"import:{row.id}")
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if job_state != "failed":
        return
    reason = REPEATED
    if not _fail_open_row(db, row, reason):
        return
    _move_aside(db, settings, row.id, Path(str(row.source_path)), reason)


def _record_errors(db: Session, errors: dict[str, str]) -> None:
    setting = db.get(AppSetting, FOLDER_ERRORS_KEY)
    if setting is None:
        if errors:
            db.add(AppSetting(key=FOLDER_ERRORS_KEY, value=errors))
    elif setting.value != errors:
        setting.value = errors
    db.commit()


def scan_once(engine: Engine, settings: Settings, now: datetime) -> bool:
    """One pass over the folders; True while a file still waits to become ready (or the pass was
    cut short), that is while the next pass has something to do without a new event."""
    started = time.monotonic()
    pending = False
    with Session(engine) as db:
        users = db.execute(select(User.id, User.username).where(User.disabled_at.is_(None))).all()
    folders: list[tuple[Path, str, UUID | None]] = [(settings.import_dir, MAIN_LABEL, None)]
    folders += [
        (settings.import_dir / name, user_label(name), user_id)
        for user_id, name in users
        if name != ERROR_DIR
    ]
    errors: dict[str, str] = {}
    listed: list[tuple[UUID | None, Listing]] = []
    for folder, label, user_id in folders:
        if (files := _list_folder(folder, label, errors)) is not None:
            listed.append((user_id, files))
    scanned = {str(folder) for folder, label, _ in folders if label not in errors}
    # the rows are read after the listing: a job that deleted a file meanwhile is already imported
    with Session(engine, expire_on_commit=False) as db:
        live = {
            str(row.source_path): row
            for row in db.scalars(
                select(SourceFile).where(
                    SourceFile.channel == "folder", SourceFile.state.in_(("seen", "ready"))
                )
            )
        }
        present = {path for _, files in listed for path in files}
        # New files first, then the rows touched longest ago, so a pass cut short by its time
        # budget never starves the files at the end of the listing.
        order = sorted(
            ((u, p, st) for u, files in listed for p, st in files.items()),
            key=lambda item: (item[1] in live, live[item[1]].updated_at if item[1] in live else 0),
        )
        for user_id, path, stat in order:
            if (row := live.get(path)) is None:
                _first_sighting(db, settings, now, path, stat, user_id)
                pending = True
            else:
                _follow(db, settings, now, row, stat)
                pending |= row.state != "ready"
            if time.monotonic() - started > LOCK_TTL.total_seconds() / 2:
                pending = True
                break  # the lock is renewed once per pass; the next pass continues
        for path, row in live.items():
            if str(Path(path).parent) not in scanned:
                continue
            if path not in present:
                _fail_open_row(db, row, GONE, removed=True)
            elif row.state == "ready":
                _sweep_stuck(db, settings, row)
        _record_errors(db, errors)
    return pending


def _scan(engine: Engine, settings: Settings, name: str) -> bool:
    """A pass if this watcher holds the lock; True when the next should not wait for an event."""
    now = datetime.now(UTC)
    try:
        if acquire_lock(engine, WATCHER_LOCK, name, LOCK_TTL, now):
            return scan_once(engine, settings, now)
    except Exception:
        log.exception("folder scan failed")
    return True  # another watcher holds the lock, or the pass failed: try again soon


def _poll(engine: Engine, settings: Settings, stop: threading.Event, name: str) -> None:
    while not stop.is_set():
        _scan(engine, settings, name)
        stop.wait(settings.poll_seconds)


def _watch_events(engine: Engine, settings: Settings, stop: threading.Event, name: str) -> None:
    settings.import_dir.mkdir(parents=True, exist_ok=True)
    _scan(engine, settings, name)
    # pending at first: a file that came after the scan but before the watch was set up has no
    # event, and the first timeout finds it
    pending, last_full = True, time.monotonic()
    for changes in watch(
        settings.import_dir,
        stop_event=stop,
        debounce=DEBOUNCE_MS,
        recursive=True,
        rust_timeout=settings.poll_seconds * 1000,
        yield_on_timeout=True,
        ignore_permission_denied=True,
        watch_filter=None,
    ):
        full = time.monotonic() - last_full >= FULL_SCAN.total_seconds()
        if changes or pending or full:
            pending = _scan(engine, settings, name)
            if full:
                last_full = time.monotonic()
        else:  # idle: the lock only lives for a few seconds
            try:
                acquire_lock(engine, WATCHER_LOCK, name, LOCK_TTL, datetime.now(UTC))
            except Exception:
                log.exception("could not renew the folder watcher lock")


def run_watcher(settings: Settings, stop: threading.Event, name: str) -> None:
    engine = make_engine(settings.database_url)
    try:
        if not settings.import_polling:
            try:
                _watch_events(engine, settings, stop, name)
            except (OSError, RuntimeError) as error:
                log.warning(
                    "cannot watch %s for changes (%s); checking it every %s s instead",
                    settings.import_dir,
                    error,
                    settings.poll_seconds,
                )
        _poll(engine, settings, stop, name)
    finally:
        try:
            release_lock(engine, WATCHER_LOCK, name)
        except Exception:
            log.exception("could not release the folder watcher lock")
        engine.dispose()
