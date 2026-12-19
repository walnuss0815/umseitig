from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.jobs.queue import Priority, enqueue
from umseitig.models import Job


def enqueue_analysis(db: Session, side_id: UUID, edit_version: int) -> None:
    """Queues the analysis of a side, once per edit version; it only runs for a front.

    A version whose analysis failed for good is not queued again: it would fail on every search.
    """
    key = f"analysis:{side_id}:{edit_version}"
    if db.scalar(select(Job.id).where(Job.dedupe_key == key, Job.state == "failed").limit(1)):
        return
    enqueue(
        db,
        "analysis.front",
        {"side_id": str(side_id)},
        priority=Priority.ANALYSIS,
        dedupe_key=key,
    )


def schedule_search(db: Session) -> None:
    """Queues a search for duplicates unless one is already waiting.

    A running search may have missed what the caller just changed, so only a queued one counts.
    """
    waiting = db.scalar(
        select(Job.id).where(Job.type == "duplicates.search", Job.state == "queued").limit(1)
    )
    if waiting is None:
        enqueue(db, "duplicates.search", {}, priority=Priority.ANALYSIS)
