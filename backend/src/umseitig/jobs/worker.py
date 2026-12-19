import logging
import os
import socket
import threading
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.imports import importer as _importer  # noqa: F401  (registers import.file)
from umseitig.imports.watcher import run_watcher
from umseitig.jobs import queue, registry
from umseitig.library import trash
from umseitig.storage import previews as _previews  # noqa: F401  (registers previews.render)

log = logging.getLogger(__name__)

PURGE_EVERY = timedelta(hours=1)


def _now() -> datetime:
    return datetime.now(UTC)


def _heartbeat(engine: Engine, job: queue.ClaimedJob, name: str, done: threading.Event) -> None:
    interval = min(queue.HEARTBEAT_SECONDS, queue.LEASE.total_seconds() / 3)
    while not done.wait(interval):
        try:
            if not queue.extend_lease(engine, job.id, name, _now()):
                log.warning("lost lease on job %s", job.id)
                return
        except Exception:
            log.exception("lease extension failed for job %s", job.id)


def _run(engine: Engine, name: str, job: queue.ClaimedJob) -> None:
    try:
        handler = registry.get(job.type)
    except KeyError:
        queue.fail(engine, job.id, name, "unknown job type", _now())
        return
    done = threading.Event()
    beat = threading.Thread(target=_heartbeat, args=(engine, job, name, done), daemon=True)
    beat.start()
    try:
        try:
            handler(job.payload)
        finally:
            # also runs for SystemExit/KeyboardInterrupt, so the lease is never renewed after
            done.set()
            beat.join()
    except queue.RetryLater as retry:
        queue.retry_later(engine, job.id, name, retry.delay, _now())
    except Exception as error:
        log.exception("job %s (%s) failed", job.id, job.type)
        queue.fail(engine, job.id, name, f"{type(error).__name__}: {error}"[:2000], _now())
    else:
        queue.complete(engine, job.id, name)


def run_worker(
    settings: Settings,
    *,
    stop: threading.Event | None = None,
    idle_sleep: float = 1.0,
    name: str | None = None,
    watch_folders: bool = False,
) -> None:
    stop = stop or threading.Event()
    name = name or f"{socket.gethostname()}:{os.getpid()}"
    engine = make_engine(settings.database_url)
    last_purge: datetime | None = None
    watcher = threading.Thread(target=run_watcher, args=(settings, stop, name), daemon=True)
    try:
        try:
            with Session(engine) as db, db.begin():
                trash.schedule(db, _now())
        except Exception:
            log.exception("could not schedule the trash purge")
        if watch_folders:
            watcher.start()
        while not stop.is_set():
            now = _now()
            try:
                if last_purge is None or now - last_purge >= PURGE_EVERY:
                    queue.purge_finished(engine, now)
                    last_purge = now
                job = queue.claim(engine, name, now)
            except Exception:
                log.exception("job queue unavailable")
                job = None
            if job is None:
                stop.wait(idle_sleep)
            else:
                _run(engine, name, job)
    finally:
        if watcher.is_alive():
            stop.set()
            watcher.join(10)
        engine.dispose()
