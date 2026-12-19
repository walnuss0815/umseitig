from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Engine, and_, delete, not_, or_, select, update
from sqlalchemy.orm import Session

from umseitig.models import Job
from umseitig.models import now as utcnow


class Priority(IntEnum):
    IMPORT = 10
    PREVIEW = 20
    ANALYSIS = 25
    EXPORT = 30
    AI = 40
    MAINTENANCE = 50


MAX_ATTEMPTS = 4
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=25))
LEASE = timedelta(seconds=60)
HEARTBEAT_SECONDS = 20
KEEP_FINISHED = timedelta(days=7)
# model jobs run on a loop of their own, so a slow or offline model never holds up imports,
# previews or exports
AI_TYPES = ("ai.*",)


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
    if dedupe_key is not None:
        existing = db.scalar(
            select(Job.id).where(Job.dedupe_key == dedupe_key, Job.state.in_(("queued", "running")))
        )
        if existing is not None:
            return existing
    # shortcut: two simultaneous enqueues of one dedupe_key raise IntegrityError on the second,
    # upgrade to INSERT ... ON CONFLICT DO NOTHING if a caller needs that to be silent.
    job = Job(
        type=type,
        payload=payload,
        priority=priority,
        dedupe_key=dedupe_key,
        run_after=run_after or utcnow(),
    )
    db.add(job)
    db.flush()
    return job.id


def _type_in(patterns: Sequence[str]) -> ColumnElement[bool]:
    return or_(
        *(
            Job.type.startswith(p[:-1], autoescape=True) if p.endswith("*") else Job.type == p
            for p in patterns
        )
    )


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
    prefix; a job whose payload names one of `skip_readers` as its `reader` is left alone."""
    wanted: list[ColumnElement[bool]] = []
    if types:
        wanted.append(_type_in(types))
    if exclude_types:
        wanted.append(not_(_type_in(exclude_types)))
    if skip_readers:
        reader = Job.payload["reader"].as_string()
        wanted.append(or_(reader.is_(None), reader.not_in(list(skip_readers))))
    pick = (
        select(Job.id)
        .where(
            or_(
                and_(Job.state == "queued", Job.run_after <= now),
                and_(Job.state == "running", Job.lease_until < now),
            ),
            Job.attempts < MAX_ATTEMPTS,
            *wanted,
        )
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
            .where(Job.state == "running", Job.lease_until < now, Job.attempts >= MAX_ATTEMPTS)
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
    with engine.begin() as conn:
        result = conn.execute(
            delete(Job).where(
                Job.state.in_(("done", "failed")), Job.updated_at < now - KEEP_FINISHED
            )
        )
    return result.rowcount
