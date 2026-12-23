import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from typing import Any, NoReturn

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from umseitig.config import Settings, get_settings
from umseitig.db import make_engine
from umseitig.export.build import build_export_file
from umseitig.export.errors import ExportError
from umseitig.export.metadata import ExifTool
from umseitig.export.runs import job_key
from umseitig.export.secrets import SecretUnreadable
from umseitig.export.targets import open_target
from umseitig.export.targets.base import (
    DEFAULT_PARALLEL_EXPORTS,
    MAX_PARALLEL_EXPORTS,
    TargetClient,
    TargetError,
    TargetUnreachable,
)
from umseitig.export.template import render_album_description
from umseitig.jobs.queue import RetryLater
from umseitig.jobs.registry import register
from umseitig.library.photos import usable
from umseitig.models import Album, ExportItem, ExportRun, ExportTarget, Job, Photo, now

log = logging.getLogger(__name__)

BATCH_ITEMS = 20
BATCH_SECONDS = 60
MAX_ITEM_ATTEMPTS = 3
# shortcut: a photo changed more often than this, each time followed by a kill before the item
# was saved, may leave an older build behind under its own number; raise it if that ever shows
KEPT_BUILDS = 5
UNREACHABLE_DELAY = timedelta(minutes=2)
KEY_DELAY = timedelta(minutes=15)
CONTINUE = timedelta(0)
OPEN = ("waiting", "sent")


def earlier_builds(current: str | None, earlier: list[str] | None, new: str) -> list[str]:
    """The SHA-1s of the builds before `new` that may have reached the target, newest first: the
    item's current build and the ones before it, without repeats, at most KEPT_BUILDS."""
    return [sha for sha in dict.fromkeys([current, *(earlier or [])]) if sha and sha != new][
        :KEPT_BUILDS
    ]


def _fail(db: Session, item: ExportItem, code: str) -> None:
    item.state, item.error = "failed", code
    db.commit()


def _process(
    db: Session,
    settings: Settings,
    run: ExportRun,
    item: ExportItem,
    client: TargetClient,
    albums: dict[str, Any],
    exiftool: ExifTool,
) -> None:
    item.attempts += 1
    db.commit()  # before the work, so that an item that kills the worker is not tried forever
    if item.attempts > MAX_ITEM_ATTEMPTS:
        _fail(db, item, item.error or "too_many_attempts")  # the last trouble is the reason
        return
    built = None
    try:
        photo = db.get(Photo, item.photo_id)
        if not usable(photo):
            raise ExportError("photo_gone")
        assert photo is not None  # noqa: S101
        if item.state == "waiting":
            version = photo.version
            built = build_export_file(
                db,
                settings,
                photo,
                language=run.content_language,
                template=run.template,
                extra_tags=client.extra_tags(photo, run.content_language),
                exiftool=exiftool,
            )
            # earlier tries may have sent files with other bytes, and a try that was killed
            # before it sent anything must not make the target forget the one before it
            earlier = earlier_builds(item.file_sha1, item.earlier_sha1s, built.sha1)
            # written only now: a change before the build would keep SQLite's write lock through it
            item.photo_version = version
            item.file_sha256, item.file_sha1, item.earlier_sha1s = built.sha256, built.sha1, earlier
            if earlier:
                built = replace(built, earlier_sha1=tuple(earlier))
            db.commit()  # the checksums are saved before anything is sent
        album = None
        if item.album_name is not None:
            album = albums[item.album_name]
            if isinstance(album, Exception):  # its preparation failed: so does this item
                raise TargetError(client.describe_error(album))
        result = client.send(built, item, album, photo)
        item.state, item.remote_id, item.error = result.state, result.remote_id, None
        if result.file_name:
            item.file_name = result.file_name
        item.attempts -= 1  # only tries that went wrong count
        db.commit()
    except TargetUnreachable as error:
        db.rollback()
        if error.counts:
            item.error = error.code  # the reason, should this be the last try
        else:
            item.attempts -= 1  # the target was at fault, not the photo
        db.commit()
        raise
    except Exception as error:
        db.rollback()
        code = client.describe_error(error)
        log.warning("export of %s failed: %s (%s)", item.photo_id, code, error, exc_info=True)
        _fail(db, item, code)
    finally:
        if built is not None:
            built.path.unlink(missing_ok=True)


def _prepare_album(
    db: Session, run: ExportRun, client: TargetClient, name: str, description: str | None
) -> Any:
    """Looks up or creates the album with the target row locked, so that two runs to one target
    do not both create it (SQLite has no row locks; its writers wait for each other anyway)."""
    db.execute(select(ExportTarget.id).where(ExportTarget.id == run.target_id).with_for_update())
    try:
        return client.prepare_album(name, description=description)
    finally:
        db.commit()  # ends the lock


def _delay(error: TargetUnreachable) -> timedelta:
    return KEY_DELAY if error.key else UNREACHABLE_DELAY


def _wait(db: Session, run: ExportRun, code: str, delay: timedelta) -> NoReturn:
    run.state, run.error = "waiting", code
    db.commit()
    raise RetryLater(delay)


def _client(db: Session, settings: Settings, run: ExportRun) -> TargetClient | None:
    """The opened target; None when it is disabled, which fails what is left of the run."""
    target = db.get(ExportTarget, run.target_id)
    if target is None or not target.enabled:
        db.execute(
            update(ExportItem)
            .where(ExportItem.run_id == run.id, ExportItem.state.in_(OPEN))
            .values(state="failed", error="target_disabled")
        )
        return None
    client = None
    try:
        client = open_target(settings, target)
        client.check()
    except SecretUnreadable:
        log.warning("target %s: target_key_unreadable (the secret key changed?)", target.name)
        _wait(db, run, "target_key_unreadable", KEY_DELAY)
    except TargetUnreachable as error:
        if client is not None:
            client.close()
        log.warning("target %s unreachable: %s", target.name, error)
        _wait(db, run, error.code, _delay(error))
    except BaseException:
        if client is not None:
            client.close()
        raise
    return client


def _finish(db: Session, run: ExportRun) -> bool:
    """Ends the run unless a retry added work meanwhile; True when items remain."""
    db.execute(select(ExportRun.id).where(ExportRun.id == run.id).with_for_update())
    db.refresh(run)
    waiting = db.scalar(
        select(func.count()).where(ExportItem.run_id == run.id, ExportItem.state.in_(OPEN))
    )
    if waiting:
        return True
    failed = db.scalar(
        select(func.count()).where(ExportItem.run_id == run.id, ExportItem.state == "failed")
    )
    run.state, run.finished_at = ("failed" if failed else "done"), now()
    # with the run still locked, so that a retry sees either the job's key or a free one: the job
    # is running until it returns, and its key would make the retry's enqueue a no-op
    db.execute(
        update(Job)
        .where(Job.dedupe_key == job_key(run.id), Job.state == "running")
        .values(dedupe_key=None)
    )
    db.commit()
    return False


def parallel_exports(target: ExportTarget) -> int:
    """How many items of a batch are sent at once; rows from before the setting count 4."""
    value = target.settings.get("parallel_exports", DEFAULT_PARALLEL_EXPORTS)
    if not isinstance(value, int):
        value = DEFAULT_PARALLEL_EXPORTS
    return max(1, min(MAX_PARALLEL_EXPORTS, value))


def _album_descriptions(db: Session, names: Iterable[str], language: str) -> dict[str, str | None]:
    """The album text per album name; None when the name is not one album's or the text is empty."""
    if not (wanted := list(names)):
        return {}
    found: dict[str, list[Album]] = defaultdict(list)
    for album in db.scalars(select(Album).where(Album.name.in_(wanted))):
        found[album.name].append(album)
    return {
        name: (render_album_description(albums[0], language) or None) if len(albums) == 1 else None
        for name, albums in found.items()
    }


def _prepare_albums(
    db: Session, run: ExportRun, client: TargetClient, names: Iterable[str]
) -> dict[str, Any]:
    """Each album once, before the lanes start; one that cannot be made fails its items later."""
    albums: dict[str, Any] = {}
    descriptions = _album_descriptions(db, names, run.content_language)
    for name in names:
        try:
            albums[name] = _prepare_album(db, run, client, name, descriptions.get(name))
        except TargetUnreachable:
            raise
        except Exception as error:
            albums[name] = error
    return albums


def _lane(
    engine: Engine,
    settings: Settings,
    run_id: uuid.UUID,
    todo: deque[uuid.UUID],
    deadline: float,
    halt: threading.Event,
    albums: dict[str, Any],
) -> TargetUnreachable | None:
    """Sends items from `todo` until it is empty, the batch's time is up or another lane met an
    unreachable target; its own session, ExifTool and target client, all closed at the end."""
    try:
        with Session(engine) as db, ExifTool(settings.exiftool) as exiftool:
            run = db.get_one(ExportRun, run_id)
            client = open_target(settings, db.get_one(ExportTarget, run.target_id))
            try:
                while not halt.is_set() and time.monotonic() < deadline:
                    try:
                        photo_id = todo.popleft()
                    except IndexError:
                        return None
                    item = db.get(ExportItem, (run_id, photo_id))
                    if item is None or item.state not in OPEN:
                        continue
                    _process(db, settings, run, item, client, albums, exiftool)
                    if item.state == "sent":  # the file is there, the album step is left
                        _process(db, settings, run, item, client, albums, exiftool)
                return None
            finally:
                client.close()
    except TargetUnreachable as error:
        halt.set()
        return error
    except BaseException:
        halt.set()  # the other lanes stop after their item; the batch fails with this error
        raise


def run_batch(engine: Engine, settings: Settings, run_id: uuid.UUID) -> bool:
    """Sends up to BATCH_ITEMS items per lane or BATCH_SECONDS worth; True when more are left."""
    deadline = time.monotonic() + BATCH_SECONDS
    with Session(engine) as db:
        run = db.get(ExportRun, run_id)
        if run is None or run.state in ("done", "failed"):
            return False  # a job that was reclaimed after its run ended; a retry reopens a run
        client = _client(db, settings, run)
        if client is not None:
            run.error = None
            if run.state != "running":
                run.state, run.finished_at = "running", None
        db.commit()
        if client is None:
            return _finish(db, run)
        try:
            lanes = parallel_exports(db.get_one(ExportTarget, run.target_id))
            open_items = (
                select(ExportItem.photo_id, ExportItem.album_name)
                .where(ExportItem.run_id == run_id, ExportItem.state.in_(OPEN))
                .order_by(ExportItem.album_name, ExportItem.file_name, ExportItem.photo_id)
            )
            # An item with a charged try may have been in flight when a worker died. Those go one
            # at a time, so that only the item that kills the worker keeps being charged.
            rows = db.execute(open_items.where(ExportItem.attempts > 0).limit(BATCH_ITEMS)).all()
            if rows:
                lanes = 1
            else:
                rows = db.execute(open_items.limit(BATCH_ITEMS * lanes)).all()
            if rows:
                names = dict.fromkeys(name for _, name in rows if name is not None)
                albums = _prepare_albums(db, run, client, names)
                todo, halt = deque(photo_id for photo_id, _ in rows), threading.Event()
                with ThreadPoolExecutor(min(lanes, len(rows))) as pool:
                    lanes_run = [
                        pool.submit(_lane, engine, settings, run_id, todo, deadline, halt, albums)
                        for _ in range(min(lanes, len(rows)))
                    ]
                    stopped = [error for lane in lanes_run if (error := lane.result())]
                if stopped:
                    log.warning("target went away during an export: %s", stopped[0])
                    _wait(db, run, stopped[0].code, _delay(stopped[0]))
        except TargetUnreachable as error:  # while the albums were prepared
            log.warning("target went away during an export: %s", error)
            _wait(db, run, error.code, _delay(error))
        finally:
            client.close()
        return _finish(db, run)


@register("export.run")
def export_run_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        more = run_batch(engine, settings, uuid.UUID(payload["run_id"]))
    finally:
        engine.dispose()
    if more:
        raise RetryLater(CONTINUE)  # the same job goes back to the queue, so imports go first
