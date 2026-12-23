import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from umseitig.ai import orientation as _orientation  # noqa: F401  (registers orientation.detect)
from umseitig.ai import read as _read  # noqa: F401  (registers ai.read_*)
from umseitig.ai import schedule as _schedule  # noqa: F401  (registers readings.enqueue_all)
from umseitig.ai import suggest as _suggest  # noqa: F401  (registers suggest.photo and .album)
from umseitig.ai import synonyms as _synonyms  # noqa: F401  (registers ai.place_synonyms)
from umseitig.ai.readers import all_waiting, waiting_slots
from umseitig.ai.readers_config import sync_config_reader
from umseitig.analysis import front as _front  # noqa: F401  (registers analysis.front)
from umseitig.analysis import pairs as _pairs  # noqa: F401  (registers duplicates.search)
from umseitig.analysis.schedule import schedule_search
from umseitig.auth.sessions import delete_expired_sessions
from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.export import job as _export_job  # noqa: F401  (registers export.run)
from umseitig.imports import importer as _importer  # noqa: F401  (registers import.file)
from umseitig.imports.sessions import fail_abandoned_uploads
from umseitig.imports.watcher import run_watcher
from umseitig.jobs import heartbeat, queue, registry
from umseitig.library import trash
from umseitig.places.backfill import schedule_places_backfill  # also registers places.backfill
from umseitig.storage import previews as _previews  # noqa: F401  (registers previews.render)
from umseitig.storage.autocrop import schedule_backfill  # also registers crop.detect
from umseitig.storage.cleanup import sweep_tmp

log = logging.getLogger(__name__)

PURGE_EVERY = timedelta(hours=1)
# seconds between tries to record a job's end; together well within the lease
FINISH_BACKOFF = (1, 2, 5, 10)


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


def _finish(job: queue.ClaimedJob, record: Callable[[], object]) -> None:
    """Records the end of a job. A locked or unreachable database must not end the worker: after
    the last try the job is left to its lease, and runs again once that has run out."""
    for delay in (*FINISH_BACKOFF, None):
        try:
            record()
            return
        except OperationalError:
            if delay is None:
                log.exception("could not record the end of job %s", job.id)
                return
            log.warning("could not record the end of job %s, trying again", job.id)
            time.sleep(delay)


def _run(engine: Engine, name: str, job: queue.ClaimedJob) -> None:
    try:
        handler = registry.get(job.type)
    except KeyError:
        _finish(job, lambda: queue.fail(engine, job.id, name, "unknown job type", _now()))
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
        delay = retry.delay
        _finish(job, lambda: queue.retry_later(engine, job.id, name, delay, _now()))
    except Exception as error:
        log.exception("job %s (%s) failed", job.id, job.type)
        message = f"{type(error).__name__}: {error}"[:2000]
        _finish(job, lambda: queue.fail(engine, job.id, name, message, _now()))
    else:
        _finish(job, lambda: queue.complete(engine, job.id, name))


def _work(
    engine: Engine,
    name: str,
    stop: threading.Event,
    idle_sleep: float,
    pick: Callable[[datetime], queue.ClaimedJob | None],
    before: Callable[[datetime], None] = lambda _: None,
) -> None:
    while not stop.is_set():
        now = _now()
        try:
            before(now)
            job = pick(now)
        except Exception:
            log.exception("job queue unavailable")
            job = None
        if job is None:
            stop.wait(idle_sleep)
        else:
            try:
                _run(engine, name, job)
            except Exception:  # a loop must not end silently: the job is left to its lease
                log.exception("job %s (%s) could not be run", job.id, job.type)


def run_worker(
    settings: Settings,
    *,
    stop: threading.Event | None = None,
    idle_sleep: float = 1.0,
    name: str | None = None,
    watch_folders: bool = False,
) -> None:
    """Runs every job except the model jobs, see `run_ai_worker`."""
    stop = stop or threading.Event()
    name = name or f"{socket.gethostname()}:{os.getpid()}"
    engine = make_engine(settings.database_url)
    last_purge: datetime | None = None
    watcher = threading.Thread(target=run_watcher, args=(settings, stop, name), daemon=True)
    # its own thread: a long job must not make the worker look dead
    beating = threading.Event()
    pulse = threading.Thread(target=heartbeat.run, args=(engine, name, beating), daemon=True)
    pulse.start()

    def purge(now: datetime) -> None:
        nonlocal last_purge
        if last_purge is None or now - last_purge >= PURGE_EVERY:
            try:  # the server may die at any time, not only when this worker starts
                with Session(engine) as db, db.begin():
                    fail_abandoned_uploads(db, now)
            except Exception:  # must not keep the loop from picking jobs
                log.exception("could not fail the abandoned uploads")
            try:  # a killed upload or export never reaches its `finally`
                sweep_tmp(settings.data_dir, now=now.timestamp())
            except Exception:
                log.exception("could not clean data/tmp")
            try:
                with Session(engine) as db, db.begin():
                    delete_expired_sessions(db, now)
            except Exception:
                log.exception("could not delete the expired login sessions")
            queue.purge_finished(engine, now)
            last_purge = now

    if warning := settings.places_warning():
        log.warning(warning)
    try:
        try:
            with Session(engine) as db, db.begin():
                trash.schedule(db, _now())
        except Exception:
            log.exception("could not schedule the trash purge")
        try:
            with Session(engine) as db, db.begin():
                schedule_backfill(db)
        except Exception:
            log.exception("could not schedule the crop backfill")
        try:
            with Session(engine) as db, db.begin():
                schedule_places_backfill(db)
        except Exception:
            log.exception("could not schedule the places backfill")
        try:  # also queues the analysis of fronts that have none: the backfill for old libraries
            with Session(engine) as db, db.begin():
                schedule_search(db)
        except Exception:
            log.exception("could not schedule the duplicate search")
        if watch_folders:
            watcher.start()
        _work(
            engine,
            name,
            stop,
            idle_sleep,
            lambda now: queue.claim(engine, name, now, exclude_types=queue.AI_TYPES),
            purge,
        )
    finally:
        if watcher.is_alive():
            stop.set()
            watcher.join(10)
        beating.set()
        pulse.join(10)
        engine.dispose()


def run_ai_worker(
    settings: Settings,
    *,
    stop: threading.Event | None = None,
    idle_sleep: float = 1.0,
    name: str | None = None,
) -> None:
    """Runs the model jobs only, on a loop of its own so that they never hold up the other jobs.

    Jobs of a reader that is unreachable stay queued until its `next_try_at`.
    """
    stop = stop or threading.Event()
    name = name or f"{socket.gethostname()}:{os.getpid()}:ai"
    engine = make_engine(settings.database_url)
    try:  # the bundled server from the configuration becomes reader_1, unless an admin set one
        with Session(engine) as db, db.begin():
            sync_config_reader(db, settings)
    except Exception:
        log.exception("could not store the reader from the configuration")

    def pick(now: datetime) -> queue.ClaimedJob | None:
        with Session(engine) as db:
            if all_waiting(db, now):
                return None
            waiting = waiting_slots(db, now)
        return queue.claim(engine, name, now, types=queue.AI_TYPES, skip_readers=waiting)

    try:
        _work(engine, name, stop, idle_sleep, pick)
    finally:
        engine.dispose()
