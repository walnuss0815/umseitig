from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Engine, and_, delete, not_, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.models import Job, PhotoSide
from umseitig.models import now as utcnow


class Priority(IntEnum):
    PREVIEW = 5
    IMPORT = 10
    ANALYSIS = 25
    EXPORT = 30
    AI = 40
    MAINTENANCE = 50


MAX_ATTEMPTS = 4
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=25))
LEASE = timedelta(seconds=60)
HEARTBEAT_SECONDS = 20
KEEP_FINISHED = timedelta(days=7)
# a failed job of these types stays while its side (second part of the key) exists at the edit
# version in the key (third part): the key keeps the schedulers from queueing that version again.
# Unparsable keys are dropped.
KEEP_FAILED = ("analysis.front", "orientation.detect")
CHUNK = 1000  # ids per query, well below the bind-parameter limit of SQLite and psycopg
# model jobs run on a loop of their own, so a slow or offline model never holds up imports,
# previews or exports
AI_TYPES = ("ai.*",)
# the payload key naming the reader slot a model job needs, see `claim`
READER_KEY = "reader"


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    type: str
    payload: dict[str, Any]
    attempts: int


class RetryLater(Exception):
    def __init__(self, delay: timedelta) -> None:
        super().__init__(f"retry in {delay}")
        self.delay = delay


def enqueue(
    db: Session,
    type: str,
    payload: dict[str, Any],
    *,
    priority: int,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
) -> UUID:
    def open_job() -> UUID | None:
        return db.scalar(
            select(Job.id).where(Job.dedupe_key == dedupe_key, Job.state.in_(("queued", "running")))
        )

    if dedupe_key is not None and (existing := open_job()) is not None:
        return existing
    job = Job(
        type=type,
        payload=payload,
        priority=priority,
        dedupe_key=dedupe_key,
        run_after=run_after or utcnow(),
    )
    try:
        with db.begin_nested():  # the savepoint keeps the caller's other work on a lost race
            db.add(job)
    except IntegrityError:
        # another transaction queued the same key between the check and the insert
        if dedupe_key is not None and (existing := open_job()) is not None:
            return existing
        raise
    return job.id


def _type_in(patterns: Sequence[str], engine: Engine) -> ColumnElement[bool]:
    """A range on the type column, not LIKE: LIKE ignores case on SQLite and cannot use an index.

    `ai.*` is `type >= 'ai.' AND type < 'ai/'`, `/` being the character after `.`. PostgreSQL
    compares with the database's collation, which may skip punctuation, so it is forced to `C`.
    """
    column = Job.type.collate("C") if engine.dialect.name == "postgresql" else Job.type
    wanted: list[ColumnElement[bool]] = []
    for pattern in patterns:
        if not pattern.endswith("*"):
            wanted.append(column == pattern)
        elif prefix := pattern[:-1]:
            upper = prefix[:-1] + chr(ord(prefix[-1]) + 1)
            wanted.append(and_(column >= prefix, column < upper))
        else:
            wanted.append(true())
    return or_(*wanted)


def claim(
    engine: Engine,
    worker: str,
    now: datetime,
    *,
    types: Sequence[str] | None = None,
    exclude_types: Sequence[str] | None = None,
    skip_readers: Collection[str] = (),
) -> ClaimedJob | None:
    """Takes the next job. `types` and `exclude_types` list job types, a trailing `*` matching a
    prefix; a job whose payload names one of `skip_readers` as its `reader` is left alone.

    When nothing matches, no write lock is taken: a read-only look comes first, so an idle loop
    does not queue behind the writers on SQLite.
    """
    wanted: list[ColumnElement[bool]] = []
    if types:
        wanted.append(_type_in(types, engine))
    if exclude_types:
        wanted.append(not_(_type_in(exclude_types, engine)))
    if skip_readers:
        reader = Job.payload[READER_KEY].as_string()
        wanted.append(or_(reader.is_(None), reader.not_in(list(skip_readers))))
    claimable = and_(
        or_(
            and_(Job.state == "queued", Job.run_after <= now),
            and_(Job.state == "running", Job.lease_until < now),
        ),
        Job.attempts < MAX_ATTEMPTS,
        *wanted,
    )
    # a job that ran out of attempts while leased is failed below, so it also wakes the claim
    exhausted = and_(Job.state == "running", Job.lease_until < now, Job.attempts >= MAX_ATTEMPTS)
    with engine.connect() as conn:
        if conn.execute(select(Job.id).where(or_(claimable, exhausted)).limit(1)).first() is None:
            return None
    pick = (
        select(Job.id)
        .where(claimable)
        .order_by(Job.priority, Job.run_after)
        .limit(1)
        # ignored by the SQLite compiler, where BEGIN IMMEDIATE serialises claims instead
        .with_for_update(skip_locked=True)
        .correlate(None)
        .scalar_subquery()
    )
    with engine.connect() as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        conn.execute(
            update(Job)
            .where(exhausted)
            .values(state="failed", error="lease expired", lease_until=None, updated_at=now)
        )
        row = conn.execute(
            update(Job)
            .where(Job.id == pick)
            .values(
                state="running",
                worker=worker,
                attempts=Job.attempts + 1,
                lease_until=now + LEASE,
                updated_at=now,
            )
            .returning(Job.id, Job.type, Job.payload, Job.attempts)
        ).one_or_none()
        conn.commit()
    if row is None:
        return None
    return ClaimedJob(id=row.id, type=row.type, payload=row.payload, attempts=row.attempts)


def _mine(job_id: UUID, worker: str) -> tuple[Any, ...]:
    return (Job.id == job_id, Job.state == "running", Job.worker == worker)


def extend_lease(engine: Engine, job_id: UUID, worker: str, now: datetime) -> bool:
    with engine.begin() as conn:
        result = conn.execute(
            update(Job)
            .where(*_mine(job_id, worker))
            .values(lease_until=now + LEASE, updated_at=now)
        )
    return result.rowcount == 1


def complete(engine: Engine, job_id: UUID, worker: str) -> bool:
    with engine.begin() as conn:
        result = conn.execute(
            update(Job)
            .where(*_mine(job_id, worker))
            .values(state="done", lease_until=None, updated_at=utcnow())
        )
    return result.rowcount == 1


def fail(engine: Engine, job_id: UUID, worker: str, error: str, now: datetime) -> bool:
    with engine.begin() as conn:
        # The first write also takes the write lock, so the follow-up update cannot race.
        attempts = conn.execute(
            update(Job)
            .where(*_mine(job_id, worker))
            .values(error=error, updated_at=now)
            .returning(Job.attempts)
        ).scalar_one_or_none()
        if attempts is None:
            return False
        values: dict[str, Any] = {"state": "failed", "worker": None, "lease_until": None}
        if attempts < MAX_ATTEMPTS:
            values.update(state="queued", run_after=now + BACKOFF[attempts - 1])
        conn.execute(update(Job).where(Job.id == job_id).values(**values))
    return True


def retry_later(engine: Engine, job_id: UUID, worker: str, delay: timedelta, now: datetime) -> bool:
    with engine.begin() as conn:
        result = conn.execute(
            update(Job)
            .where(*_mine(job_id, worker))
            .values(
                state="queued",
                attempts=Job.attempts - 1,
                run_after=now + delay,
                worker=None,
                lease_until=None,
                updated_at=now,
            )
        )
    return result.rowcount == 1


def purge_finished(engine: Engine, now: datetime) -> int:
    cutoff = now - KEEP_FINISHED
    with engine.begin() as conn:
        removed = conn.execute(
            delete(Job).where(
                Job.state.in_(("done", "failed")),
                Job.updated_at < cutoff,
                not_(and_(Job.state == "failed", Job.type.in_(KEEP_FAILED))),
            )
        ).rowcount
        kept = conn.execute(
            select(Job.id, Job.dedupe_key).where(
                Job.state == "failed", Job.type.in_(KEEP_FAILED), Job.updated_at < cutoff
            )
        ).all()
        wanted = {job_id: _side_version(key) for job_id, key in kept}
        sides = list({side for side, _ in filter(None, wanted.values())})
        live: set[tuple[UUID, int]] = set()
        for start in range(0, len(sides), CHUNK):
            live.update(
                (side, version)
                for side, version in conn.execute(
                    select(PhotoSide.id, PhotoSide.edit_version).where(
                        PhotoSide.id.in_(sides[start : start + CHUNK])
                    )
                )
            )
        stale = [job_id for job_id, side in wanted.items() if side not in live]
        for start in range(0, len(stale), CHUNK):
            removed += conn.execute(
                delete(Job).where(Job.id.in_(stale[start : start + CHUNK]))
            ).rowcount
    return removed


def _side_version(key: str | None) -> tuple[UUID, int] | None:
    """The side and edit version of `analysis:<side>:<n>` and `orientation:<side>:<n>:<model>`."""
    try:
        _, side, version, *_ = (key or "").split(":")
        return UUID(side), int(version)
    except ValueError:
        return None
