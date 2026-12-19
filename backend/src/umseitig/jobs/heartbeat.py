import logging
import socket
import threading
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete, select

from umseitig.jobs.locks import acquire_lock, release_lock
from umseitig.models import WorkerLock

log = logging.getLogger(__name__)

PREFIX = "heartbeat:"
INTERVAL = 15.0
STALE = timedelta(minutes=2)
FORGET_AFTER = timedelta(days=1)


def beat(engine: Engine, name: str, now: datetime) -> None:
    """Refreshes this worker's heartbeat: a `worker_lock` row whose lease is the staleness limit."""
    acquire_lock(engine, PREFIX + name, name, STALE, now)
    with engine.begin() as conn:
        conn.execute(
            delete(WorkerLock).where(
                WorkerLock.name.startswith(PREFIX, autoescape=True),
                WorkerLock.lease_until < now - FORGET_AFTER,
            )
        )


def run(engine: Engine, name: str, done: threading.Event) -> None:
    while True:
        try:
            beat(engine, name, datetime.now(UTC))
        except Exception:
            log.exception("could not write the worker heartbeat")
        if done.wait(INTERVAL):
            break
    try:
        release_lock(engine, PREFIX + name, name)
    except Exception:
        log.exception("could not remove the worker heartbeat")


def ages(engine: Engine, now: datetime) -> dict[str, float]:
    """Seconds since each worker's last heartbeat, including stale ones."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(WorkerLock.name, WorkerLock.lease_until).where(
                WorkerLock.name.startswith(PREFIX, autoescape=True)
            )
        )
        return {name: (now - (lease - STALE)).total_seconds() for name, lease in rows}


def host_is_alive(engine: Engine, now: datetime, host: str | None = None) -> bool:
    prefix = f"{PREFIX}{host or socket.gethostname()}:"
    limit = STALE.total_seconds()
    return any(name.startswith(prefix) and age < limit for name, age in ages(engine, now).items())
