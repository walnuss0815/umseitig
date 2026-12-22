from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import AiReader, Album, CustomPlace, Photo
from umseitig.settings_store import get_setting, set_setting

MARKER = "places.backfill_done"


def queue_completion(db: Session, target: Photo | Album) -> None:
    """Queues the exact lookup of a saved name that has no coordinates, and with a reader and at
    least one custom place the question which of them the name means."""
    photo = isinstance(target, Photo)
    enqueue(
        db,
        "suggest.photo" if photo else "suggest.album",
        {"photo_id" if photo else "album_id": str(target.id)},
        priority=Priority.AI,
        dedupe_key=f"suggest:place:{target.id}:{target.version}",
    )
    if db.scalar(select(CustomPlace.id).limit(1)) is None:
        return
    reader = db.scalar(
        select(AiReader.slot).where(AiReader.enabled.is_(True)).order_by(AiReader.slot).limit(1)
    )
    if reader is not None:
        enqueue(
            db,
            "ai.place_synonyms",
            {"photo_id" if photo else "album_id": str(target.id), "reader": reader},
            priority=Priority.AI,
            dedupe_key=f"synonym:{target.id}:{target.version}",
        )


def schedule_places_backfill(db: Session) -> None:
    if get_setting(db, MARKER, None) is None:
        enqueue(
            db,
            "places.backfill",
            {},
            priority=Priority.MAINTENANCE,
            dedupe_key="places.backfill",
        )


def _newest(db: Session) -> datetime | None:
    return db.scalar(select(func.max(CustomPlace.updated_at)))


@register("places.backfill")
def backfill_job(_: dict[str, Any]) -> None:
    """Queues the completion of every saved place name that has no coordinates. It only queues
    jobs: a person accepts what they find."""
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db, db.begin():
            started = _newest(db)
        with Session(engine) as db, db.begin():
            photos = select(Photo).where(
                Photo.visible.is_(True),
                Photo.deleted_at.is_(None),
                Photo.place_name.is_not(None),
                Photo.place_name != "",
                Photo.latitude.is_(None),
            )
            albums = select(Album).where(
                Album.place_name.is_not(None), Album.place_name != "", Album.latitude.is_(None)
            )
            for target in (*db.scalars(photos), *db.scalars(albums)):
                queue_completion(db, target)
        with Session(engine) as db, db.begin():
            newest = _newest(db)
            if newest is None or (started is not None and newest <= started):
                set_setting(db, MARKER, True, None)
            else:
                # its own key is still running, so the fixed one would dedupe to itself
                enqueue(
                    db,
                    "places.backfill",
                    {},
                    priority=Priority.MAINTENANCE,
                    dedupe_key=f"places.backfill:{newest.isoformat()}",
                )
    finally:
        engine.dispose()
