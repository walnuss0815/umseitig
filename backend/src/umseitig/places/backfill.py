from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from umseitig.config import get_settings
from umseitig.db import dialect_insert, make_engine
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import AiReader, Album, CustomPlace, Job, Photo, Suggestion
from umseitig.settings_store import get_setting, set_setting

MARKER = "places.backfill_done"
CHUNK = 500


@contextmanager
def probe_once(db: Session) -> Iterator[None]:
    """Within it, the reader is looked up once and the completion jobs are inserted in one
    statement at the end, however many names are completed (a bulk edit)."""
    db.info["place_reader"] = {}
    jobs: list[dict[str, Any]] = db.info.setdefault("place_jobs", [])
    try:
        yield
        if jobs:
            # an open job with the same key is kept, as `enqueue` does
            db.execute(dialect_insert(db)(Job).on_conflict_do_nothing(), jobs)
    finally:
        del db.info["place_reader"], db.info["place_jobs"]


def _reader(db: Session) -> str | None:
    """The reader that would ask which custom place a name means: none without a custom place."""
    cache: dict[str, str | None] | None = db.info.get("place_reader")
    if cache is not None and "slot" in cache:
        return cache["slot"]
    slot = None
    if db.scalar(select(CustomPlace.id).limit(1)) is not None:
        slot = db.scalar(
            select(AiReader.slot).where(AiReader.enabled.is_(True)).order_by(AiReader.slot).limit(1)
        )
    if cache is not None:
        cache["slot"] = slot
    return slot


def _queue(
    db: Session,
    photo: bool,
    target_id: UUID,
    version: int,
    reader: str | None,
    priority: Priority = Priority.AI,
) -> None:
    key = "photo_id" if photo else "album_id"
    jobs = [
        (
            "suggest.photo" if photo else "suggest.album",
            {key: str(target_id)},
            priority,
            f"suggest:place:{target_id}:{version}",
        )
    ]
    if reader is not None:
        jobs.append(
            (
                "ai.place_synonyms",
                {key: str(target_id), "reader": reader},
                Priority.AI,
                f"synonym:{target_id}:{version}",
            )
        )
    collected: list[dict[str, Any]] | None = db.info.get("place_jobs")
    for type_, payload, job_priority, dedupe_key in jobs:
        if collected is None:
            enqueue(db, type_, payload, priority=job_priority, dedupe_key=dedupe_key)
        else:
            collected.append(
                {
                    "type": type_,
                    "payload": payload,
                    "priority": job_priority,
                    "dedupe_key": dedupe_key,
                }
            )


def queue_completion(db: Session, target: Photo | Album, version: int | None = None) -> None:
    """Queues the exact lookup of a saved name that has no coordinates, and with a reader and at
    least one custom place the question which of them the name means.

    `version` is the one the save is about to give the target: a job queued for the version before
    it, and still running, would otherwise absorb this one."""
    if target.place_name and target.latitude is None:
        # a person is waiting for it: ahead of the analysis of a whole import
        _queue(
            db,
            isinstance(target, Photo),
            target.id,
            target.version if version is None else version,
            _reader(db),
            Priority.IMPORT,
        )


def queue_open_custom(db: Session, place_id: UUID, version: int) -> None:
    """After a custom place moved or went: queues the suggestions of exactly the targets with an
    open suggestion of it, so `sync` gives them its coordinates or replaces them."""
    found = db.execute(
        select(Suggestion.photo_id, Suggestion.album_id).where(
            Suggestion.state == "open", Suggestion.value_key.contains(f"custom:{place_id}")
        )
    ).all()
    for photo_id, album_id in set(found):
        target_id = photo_id or album_id
        enqueue(
            db,
            "suggest.photo" if photo_id else "suggest.album",
            {"photo_id" if photo_id else "album_id": str(target_id)},
            priority=Priority.IMPORT,
            dedupe_key=f"suggest:custom:{target_id}:{place_id}:{version}",
        )


def schedule_places_backfill(db: Session, key: str = "places.backfill") -> None:
    if get_setting(db, MARKER, None) is None:
        enqueue(db, "places.backfill", {}, priority=Priority.MAINTENANCE, dedupe_key=key)


def newest_place(db: Session) -> datetime | None:
    return db.scalar(select(func.max(CustomPlace.updated_at)))


@register("places.backfill")
def backfill_job(_: dict[str, Any]) -> None:
    """Queues the completion of every saved place name that has no coordinates. It only queues
    jobs: a person accepts what they find. Chunks of their own, so that a library with many names
    never holds the write lock of SQLite for long."""
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db, db.begin():
            started = newest_place(db)
            reader = _reader(db)
        for model in (Photo, Album):
            conditions = [
                model.place_name.is_not(None),
                model.place_name != "",
                model.latitude.is_(None),
            ]
            if model is Photo:
                conditions += [Photo.visible.is_(True), Photo.deleted_at.is_(None)]
            last: UUID | None = None
            while True:
                with Session(engine) as db, db.begin():
                    query = select(model.id, model.version).where(*conditions)
                    if last is not None:
                        query = query.where(model.id > last)
                    chunk = db.execute(query.order_by(model.id).limit(CHUNK)).all()
                    for target_id, version in chunk:
                        _queue(db, model is Photo, target_id, version, reader)
                if len(chunk) < CHUNK:
                    break
                last = chunk[-1].id
        with Session(engine) as db, db.begin():
            if db.get_bind().dialect.name == "postgresql":
                # waits for a create that is still committing, so that its place is seen below
                db.execute(text("LOCK TABLE custom_place IN SHARE MODE"))
            newest = newest_place(db)
            if newest is None or (started is not None and newest <= started):
                set_setting(db, MARKER, True, None)
            else:
                # its own key is still running, so the fixed one would dedupe to itself
                enqueue(
                    db,
                    "places.backfill",
                    {},
                    priority=Priority.MAINTENANCE,
                    dedupe_key=f"places.backfill:{newest}",
                )
    finally:
        engine.dispose()
