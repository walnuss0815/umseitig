from collections.abc import Collection
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from umseitig.models import AiReader

FIRST_DELAY = timedelta(minutes=1)
MAX_DELAY = timedelta(minutes=15)


def retry_delay(failures: int) -> timedelta:
    """1 minute after the first failure in a row, doubling up to 15 minutes."""
    return min(FIRST_DELAY * 2 ** max(failures - 1, 0), MAX_DELAY)


def mark_unreachable(db: Session, slot: str, now: datetime, error: str) -> timedelta:
    """Holds back the reader's jobs and returns how long; the caller commits.

    A reader that is not configured (no row) only gets the first delay.
    """
    failures = db.scalar(
        update(AiReader)
        .where(AiReader.slot == slot)
        .values(failures=AiReader.failures + 1, last_error=error[:2000], updated_at=now)
        .returning(AiReader.failures)
    )
    delay = retry_delay(failures or 1)
    db.execute(update(AiReader).where(AiReader.slot == slot).values(next_try_at=now + delay))
    return delay


def mark_reachable(db: Session, slot: str, now: datetime) -> None:
    db.execute(
        update(AiReader)
        .where(AiReader.slot == slot)
        .values(failures=0, next_try_at=None, last_error=None, last_seen_at=now, updated_at=now)
    )


def waiting_slots(db: Session, now: datetime) -> Collection[str]:
    """The readers whose jobs must not be claimed yet."""
    return set(db.scalars(select(AiReader.slot).where(AiReader.next_try_at > now)))


def all_waiting(db: Session, now: datetime) -> bool:
    """Whether readers are enabled and every one of them is waiting, so no model job can run."""
    waiting = [
        next_try_at is not None and next_try_at > now
        for next_try_at in db.scalars(
            select(AiReader.next_try_at).where(AiReader.enabled.is_(True))
        )
    ]
    return bool(waiting) and all(waiting)
