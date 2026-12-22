import logging
import time
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any, NoReturn

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from umseitig.config import Settings, get_settings
from umseitig.db import make_engine
from umseitig.export.build import build_export_file
from umseitig.export.errors import ExportError
from umseitig.export.runs import job_key
from umseitig.export.secrets import SecretUnreadable
from umseitig.export.targets import open_target
from umseitig.export.targets.base import TargetClient, TargetUnreachable
from umseitig.jobs.queue import RetryLater
from umseitig.jobs.registry import register
from umseitig.library.photos import usable
from umseitig.models import ExportItem, ExportRun, ExportTarget, Job, Photo, now

log = logging.getLogger(__name__)

BATCH_ITEMS = 20
BATCH_SECONDS = 60
MAX_ITEM_ATTEMPTS = 3
UNREACHABLE_DELAY = timedelta(minutes=2)
KEY_DELAY = timedelta(minutes=15)
CONTINUE = timedelta(0)
OPEN = ("waiting", "sent")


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
            item.photo_version = photo.version
            built = build_export_file(
                db,
                settings,
                photo,
                language=run.content_language,
                template=run.template,
                extra_tags=client.extra_tags(photo, run.content_language),
            )
            earlier = item.file_sha1  # an earlier try may have sent a file with other bytes
            item.file_sha256, item.file_sha1 = built.sha256, built.sha1
            if earlier and earlier != built.sha1:
                built = replace(built, earlier_sha1=earlier)
            db.commit()  # the checksums are saved before anything is sent
        album = None
        if item.album_name is not None:
            if item.album_name not in albums:
                albums[item.album_name] = _prepare_album(db, run, client, item.album_name)
            album = albums[item.album_name]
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


def _prepare_album(db: Session, run: ExportRun, client: TargetClient, name: str) -> Any:
    """Looks up or creates the album with the target row locked, so that two runs to one target
    do not both create it (SQLite has no row locks; its writers wait for each other anyway)."""
    db.execute(select(ExportTarget.id).where(ExportTarget.id == run.target_id).with_for_update())
    try:
        return client.prepare_album(name)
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


def run_batch(engine: Engine, settings: Settings, run_id: uuid.UUID) -> bool:
    """Sends up to BATCH_ITEMS items or BATCH_SECONDS worth; True when more are left."""
    started = time.monotonic()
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
        albums: dict[str, Any] = {}
        try:
            for _ in range(BATCH_ITEMS):
                if client is None or time.monotonic() - started >= BATCH_SECONDS:
                    break
                item = db.scalars(
                    select(ExportItem)
                    .where(ExportItem.run_id == run_id, ExportItem.state.in_(OPEN))
                    .order_by(ExportItem.album_name, ExportItem.file_name, ExportItem.photo_id)
                    .limit(1)
                ).first()
                if item is None:
                    break
                try:
                    _process(db, settings, run, item, client, albums)
                except TargetUnreachable as error:
                    log.warning("target went away during an export: %s", error)
                    _wait(db, run, error.code, _delay(error))
        finally:
            if client is not None:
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
