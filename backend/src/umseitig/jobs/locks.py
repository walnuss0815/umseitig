from datetime import datetime, timedelta

from sqlalchemy import Engine, delete, insert, or_, update
from sqlalchemy.exc import IntegrityError

from umseitig.models import WorkerLock


def acquire_lock(engine: Engine, name: str, holder: str, ttl: timedelta, now: datetime) -> bool:
    """Take the lock if it is free, expired or already ours; renews our own lock."""
    lease = now + ttl
    with engine.begin() as conn:
        taken = conn.execute(
            update(WorkerLock)
            .where(
                WorkerLock.name == name,
                or_(WorkerLock.holder == holder, WorkerLock.lease_until < now),
            )
            .values(holder=holder, lease_until=lease)
        )
    if taken.rowcount:
        return True
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(WorkerLock).values(
                    name=name, holder=holder, lease_until=lease, created_at=now
                )
            )
    except IntegrityError:
        return False
    return True


def release_lock(engine: Engine, name: str, holder: str) -> None:
    with engine.begin() as conn:
        conn.execute(delete(WorkerLock).where(WorkerLock.name == name, WorkerLock.holder == holder))
