from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from umseitig.ai import prompts
from umseitig.ai.orientation_model import MODEL_REVISION
from umseitig.ai.origin import is_confirmed, origin_field
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.queue import READER_KEY, Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import AiReader, Album, FieldOrigin, Job, Photo, PhotoSide, Reading

CHUNK = 500


def readable() -> ColumnElement[bool]:
    """Which sides are read: fronts and backs of photos that are shown, and album envelopes.

    The query must join `Photo` on the side's photo (outer).
    """
    shown = and_(
        PhotoSide.kind.in_(("front", "back")),
        Photo.visible.is_(True),
        Photo.deleted_at.is_(None),
    )
    envelope = and_(
        PhotoSide.kind == "envelope",
        exists().where(Album.envelope_side_id == PhotoSide.id),
    )
    return and_(PhotoSide.discarded_at.is_(None), or_(shown, envelope))


def language_name(db: Session) -> str:
    # imported here: export.settings leads back to storage.previews, which queues readings
    from umseitig.export.settings import get_content_language  # noqa: PLC0415

    return prompts.LANGUAGES[get_content_language(db)]


def dedupe_key(
    task: str, side_id: UUID, edit_version: int, slot: str, model: str, version: str
) -> str:
    return f"ai:{task}:{side_id}:{edit_version}:{slot}:{model}:{version}"


def done() -> ColumnElement[bool]:
    """Which readings count as made. One that failed for a passing reason (the server answered
    with an error, ran out of time, sent too much) does not: the next trigger reads again. An
    answer that stayed outside the schema twice does: asking again would give the same."""
    return or_(Reading.error.is_(None), Reading.error == "schema_mismatch")


def enqueue_readings(
    db: Session, side_ids: Iterable[UUID], *, again: bool = False, only: str | None = None
) -> int:
    """Queues a reading per side and enabled reader (just `only`, if given), once per edit version
    and prompt version.

    A side that has a reading already, or whose job failed for good, is left alone unless `again`.
    Returns how many jobs are queued; a job that was queued before counts only for `again`.
    """
    readers = select(AiReader.slot, AiReader.model).where(AiReader.enabled.is_(True))
    if only is not None:
        readers = readers.where(AiReader.slot == only)
    slots = {slot: model for slot, model in db.execute(readers.order_by(AiReader.slot))}
    ids = list(side_ids)
    if not slots or not ids:
        return 0
    language = language_name(db)
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert
    queued = 0
    for start in range(0, len(ids), CHUNK):
        sides = db.execute(
            select(PhotoSide.id, PhotoSide.kind, PhotoSide.edit_version)
            .outerjoin(Photo, Photo.id == PhotoSide.photo_id)
            .where(PhotoSide.id.in_(ids[start : start + CHUNK]), readable())
        ).all()
        wanted = [
            (side, slot, prompts.TASKS[side.kind].version(language))
            for side in sides
            for slot in slots
        ]
        keys = {
            (side.id, slot): dedupe_key(
                side.kind, side.id, side.edit_version, slot, slots[slot], version
            )
            for side, slot, version in wanted
        }
        skip = set() if again else _skip(db, wanted, keys, slots)
        rows = [
            {
                "type": f"ai.read_{side.kind}",
                "payload": {
                    "side_id": str(side.id),
                    "edit_version": side.edit_version,
                    READER_KEY: slot,
                    **({"again": True} if again else {}),
                },
                "priority": Priority.AI,
                "dedupe_key": keys[side.id, slot],
            }
            for side, slot, _ in wanted
            if (side.id, slot) not in skip
        ]
        if rows:
            # an open job with the same key is kept, as `enqueue` does
            db.execute(insert(Job).on_conflict_do_nothing(), rows)
        queued += len(rows)
    return queued


def _skip(
    db: Session, wanted: list[Any], keys: dict[tuple[UUID, str], str], models: dict[str, str]
) -> set[tuple[UUID, str]]:
    """The (side, reader) pairs not to queue: read already, queued, or failed for good."""
    made = {
        (r.side_id, r.reader_slot, r.model, r.prompt_version, r.edit_version)
        for r in db.execute(
            select(
                Reading.side_id,
                Reading.reader_slot,
                Reading.model,
                Reading.prompt_version,
                Reading.edit_version,
            ).where(Reading.side_id.in_({side.id for side, _, _ in wanted}), done())
        )
    }
    # a finished job does not count: it may have ended without a reading, say a reader was off
    # the state is checked here, not in the query: with it PostgreSQL ran the prepared query on
    # the state index and compared every open job with every key
    known = {
        key
        for key, state in db.execute(
            select(Job.dedupe_key, Job.state).where(Job.dedupe_key.in_(set(keys.values())))
        )
        if state in ("queued", "running", "failed")
    }
    return {
        (side.id, slot)
        for side, slot, version in wanted
        if (side.id, slot, models[slot], version, side.edit_version) in made
        or keys[side.id, slot] in known
    }


def enqueue_photo_readings(db: Session, photo_ids: Collection[UUID]) -> int:
    """After photos become visible: queues the readings of their fronts and backs."""
    wanted = list(photo_ids)
    ids: list[UUID] = []
    for start in range(0, len(wanted), CHUNK):
        chunk = wanted[start : start + CHUNK]
        ids += db.scalars(select(PhotoSide.id).where(PhotoSide.photo_id.in_(chunk)))
    return enqueue_readings(db, ids)


def schedule_all(db: Session, reader: AiReader) -> None:
    """After a reader starts reading or changes its model: queues the job that queues the readings
    of the library, so the request does no work per side. Call it after the flush that changed the
    reader: every change has its own job, as `updated_at` is part of the key, so turning a reader
    off and on again during a run is not mistaken for that run."""
    enqueue(
        db,
        "readings.enqueue_all",
        {"slot": reader.slot},
        priority=Priority.MAINTENANCE,
        dedupe_key=f"readings.enqueue_all:{reader.slot}:{reader.model}:{reader.updated_at.isoformat()}",
    )


@register("readings.enqueue_all")
def enqueue_all_job(payload: dict[str, Any]) -> None:
    """Queues the readings of every side for one reader, a page of sides per transaction, so no
    write lock is held for long. Running it again queues nothing that is queued already."""
    engine = make_engine(get_settings().database_url)
    last: UUID | None = None
    try:
        with Session(engine) as db:
            if not db.scalar(
                select(AiReader.id).where(
                    AiReader.slot == payload["slot"], AiReader.enabled.is_(True)
                )
            ):
                return
        while True:
            with Session(engine) as db, db.begin():
                page = select(PhotoSide.id).where(PhotoSide.kind.in_(("front", "back", "envelope")))
                if last is not None:
                    page = page.where(PhotoSide.id > last)
                ids = list(db.scalars(page.order_by(PhotoSide.id).limit(CHUNK)))
                enqueue_readings(db, ids, only=payload["slot"])
            if len(ids) < CHUNK:
                return
            last = ids[-1]
    finally:
        engine.dispose()


# --- rotation checks (the local classifier, no reader) ----------------------------------------

SIDE_KINDS = ("front", "back")


def enqueue_orientation(db: Session, side: PhotoSide, model: Path, *, again: bool = False) -> None:
    """Queues the rotation check of a side, once per edit version and model revision.

    Only front and back of a visible photo whose rotation nobody confirmed, and only when the
    model file exists and the version has no reading of this model yet. A version whose job failed
    for good is not queued again: it would fail on every search. `again` asks for it anyway.
    """
    if side.kind not in SIDE_KINDS or side.photo_id is None or not model.is_file():
        return
    shown = db.scalar(
        select(Photo.id).where(
            Photo.id == side.photo_id, Photo.visible.is_(True), Photo.deleted_at.is_(None)
        )
    )
    if shown is None or is_confirmed(db, side.photo_id, origin_field("rotation", side.kind) or ""):
        return
    done = db.scalar(
        select(Reading.id)
        .where(
            Reading.side_id == side.id,
            Reading.task == "orientation",
            Reading.edit_version == side.edit_version,
            Reading.model_version == MODEL_REVISION,
        )
        .limit(1)
    )
    key = f"orientation:{side.id}:{side.edit_version}:{MODEL_REVISION}"
    failed = db.scalar(select(Job.id).where(Job.dedupe_key == key, Job.state == "failed").limit(1))
    if again or (done is None and failed is None):
        enqueue(
            db,
            "orientation.detect",
            {"side_id": str(side.id), "edit_version": side.edit_version},
            priority=Priority.AI,
            dedupe_key=key,
        )


def enqueue_missing_orientations(db: Session, model: Path) -> None:
    """Queues the rotation check of every shown side without a reading of this model.

    A few queries for all sides, not a few per side: the keys of open and failed jobs are loaded
    once and only the missing jobs are inserted, committed per chunk.
    """
    if not model.is_file():
        return
    done = exists().where(
        Reading.side_id == PhotoSide.id,
        Reading.task == "orientation",
        Reading.edit_version == PhotoSide.edit_version,
        Reading.model_version == MODEL_REVISION,
    )
    confirmed = exists().where(
        FieldOrigin.photo_id == PhotoSide.photo_id,
        FieldOrigin.field == PhotoSide.kind + ".rotation",
        FieldOrigin.origin != "auto",
    )
    sides = db.execute(
        select(PhotoSide.id, PhotoSide.edit_version)
        .join(Photo, Photo.id == PhotoSide.photo_id)
        .where(
            Photo.visible.is_(True),
            Photo.deleted_at.is_(None),
            PhotoSide.kind.in_(SIDE_KINDS),
            ~done,
            ~confirmed,
        )
    ).all()
    known = set(
        db.scalars(
            select(Job.dedupe_key).where(
                Job.dedupe_key.startswith("orientation:", autoescape=True),
                Job.state.in_(("queued", "running", "failed")),
            )
        )
    )
    missing = [
        (side_id, version, key)
        for side_id, version in sides
        if (key := f"orientation:{side_id}:{version}:{MODEL_REVISION}") not in known
    ]
    # a search that runs meanwhile may have queued some: such a key is skipped, not an error
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert
    for start in range(0, len(missing), CHUNK):
        rows = [
            {
                "type": "orientation.detect",
                "payload": {"side_id": str(side_id), "edit_version": version},
                "priority": Priority.AI,
                "dedupe_key": key,
            }
            for side_id, version, key in missing[start : start + CHUNK]
        ]
        db.execute(insert(Job).on_conflict_do_nothing(), rows)
        db.commit()
