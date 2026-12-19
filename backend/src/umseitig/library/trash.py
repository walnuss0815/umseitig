import logging
import math
from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.imports.check import _lock_file
from umseitig.imports.sessions import _lock_session, _pair_load_rows, _reset, _settle, _show_clean
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    ImportLoad,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
)
from umseitig.models import now as utcnow
from umseitig.storage.cleanup import delete_unreferenced_files, sweep_orphan_originals

log = logging.getLogger(__name__)

RETENTION = timedelta(days=30)
BATCH = 500

# status, code, ids
Problem = tuple[int, str, list[UUID]]


def days_left(at: datetime, now: datetime) -> int:
    return max(0, math.ceil((at + RETENTION - now).total_seconds() / 86400))


def _lock_rows(
    db: Session, model: type[Photo] | type[PhotoSide] | type[Album], ids: Collection[UUID]
) -> list[Any]:
    """The rows, locked in id order; SQLite ignores row locks, so it takes its write lock first."""
    if not ids:
        return []
    if db.get_bind().dialect.name == "sqlite":
        db.execute(
            update(model)
            .where(model.id.in_(ids))
            .values(id=model.id, updated_at=model.updated_at)
            .execution_options(synchronize_session=False)
        )
    return list(
        db.scalars(
            select(model)
            .where(model.id.in_(ids))
            .order_by(model.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


def _locked(
    db: Session, photo_ids: Sequence[UUID], side_ids: Sequence[UUID]
) -> tuple[list[Photo], list[PhotoSide], Problem | None]:
    """The rows asked for, if they all are in the trash; else what is wrong, with the ids."""
    photos = {p.id: p for p in _lock_rows(db, Photo, photo_ids)}
    sides = {s.id: s for s in _lock_rows(db, PhotoSide, side_ids)}
    with_front = set(
        db.scalars(
            select(PhotoSide.photo_id).where(
                PhotoSide.photo_id.in_(list(photos)), PhotoSide.kind == "front"
            )
        )
    )
    missing = [i for i in photo_ids if i not in with_front] + [
        i for i in side_ids if i not in sides
    ]
    if missing:
        return [], [], (404, "not_found", missing)
    live = [i for i in photo_ids if photos[i].deleted_at is None]
    live += [i for i in side_ids if sides[i].discarded_at is None]
    if live:
        return [], [], (409, "not_in_trash", live)
    return list(photos.values()), list(sides.values()), None


def _standalone(
    db: Session, side: PhotoSide, file: SourceFile, session: ImportSession | None
) -> None:
    """A restored image whose load cannot be paired again becomes a photo of its own."""
    album_id = session.album_id if session else None
    photo = Photo(origin_album_id=album_id, scanned_at=file.first_seen_at, visible=True)
    db.add(photo)
    db.flush()
    side.kind, side.photo_id = "front", photo.id
    if album_id is not None:
        top = db.scalar(
            select(AlbumPhoto.position)
            .where(AlbumPhoto.album_id == album_id)
            .order_by(AlbumPhoto.position.desc())
        )
        db.add(
            AlbumPhoto(album_id=album_id, photo_id=photo.id, position=0 if top is None else top + 1)
        )
    if session is None:
        db.flush()
        _show_clean(db, [file.id])


def _repair(db: Session, session: ImportSession, number: int) -> None:
    """Pairs a load of a session that is not closed again, as the mode switch of the check does.

    Hand fixes in that load (swaps, attached backs) are dropped and its confirmation is withdrawn.
    """
    in_load = list(
        db.scalars(
            select(SourceFile)
            .where(SourceFile.session_id == session.id, SourceFile.load_number == number)
            .execution_options(populate_existing=True)
        )
    )
    _reset(db, [f.id for f in in_load if f.state in ("imported", "failed")], keep_envelope=True)
    db.execute(
        update(ImportLoad)
        .where(ImportLoad.session_id == session.id, ImportLoad.number == number)
        .values(confirmed_by=None, confirmed_at=None)
        .execution_options(synchronize_session=False)
    )
    _pair_load_rows(db, session, number, in_load, keep_envelope=True)


def restore(db: Session, photo_ids: Sequence[UUID], side_ids: Sequence[UUID]) -> Problem | None:
    """Brings photos back to the grid and discarded images back to their import.

    A discarded image becomes pending again and its load is paired anew while the session is not
    closed. In a closed session, and for a file without session, the photos are already visible
    and may be edited, so the image becomes a photo of its own instead.
    """
    # shortcut: restore locks session, photos, then albums (when re-pairing), against the order of
    # the purge, so a concurrent album edit can rarely end in a deadlock error; lock the albums
    # first if that is ever seen
    files = {
        f.id: f
        for f in db.scalars(
            select(SourceFile)
            .join(PhotoSide, PhotoSide.source_file_id == SourceFile.id)
            .where(PhotoSide.id.in_(list(side_ids)))
        )
    }
    # one global order, as the import check: session rows and loose files by id, then photos
    for target, loose in sorted(
        {(f.session_id or f.id, f.session_id is None) for f in files.values()}
    ):
        (_lock_file if loose else _lock_session)(db, target)
    photos, sides, problem = _locked(db, photo_ids, side_ids)
    if problem:
        return problem
    for photo in photos:
        photo.deleted_at = photo.deleted_by = None
        photo.version += 1
    for side in sides:
        side.discarded_at = side.discarded_by = None
    db.flush()
    sessions = {
        s.id: s
        for s in db.scalars(
            select(ImportSession)
            .where(ImportSession.id.in_({f.session_id for f in files.values() if f.session_id}))
            .execution_options(populate_existing=True)
        )
    }
    again: set[tuple[UUID, int]] = set()
    for side in sides:
        file = files[side.source_file_id]
        session = sessions.get(file.session_id) if file.session_id else None
        if session is not None and session.state != "closed" and file.load_number is not None:
            again.add((session.id, file.load_number))
        else:
            _standalone(db, side, file, session)
    for session_id, number in sorted(again):
        _repair(db, sessions[session_id], number)
    db.flush()
    for session_id in sorted({s for s, _ in again}):
        _settle(db, sessions[session_id])
    return None


def purge(
    db: Session,
    data_dir: Path,
    now: datetime,
    photo_ids: Collection[UUID] = (),
    side_ids: Collection[UUID] = (),
    *,
    cutoff: datetime | None = None,
    strict: bool = False,
) -> Problem | None:
    """Deletes trashed photos and discarded sides for good, files last.

    With `strict` an id that is unknown or not in the trash is returned as a problem and nothing
    is deleted; otherwise such rows, and with a `cutoff` rows trashed after it, are skipped.
    Dependent rows go before the photo, the files only after the commit, when no row can be seen
    using them any more.
    """

    def due(at: datetime | None) -> bool:
        return at is not None and (cutoff is None or at <= cutoff)

    # album rows come first, as everywhere: they are read unlocked to know which ones to take
    near = set(db.scalars(select(PhotoSide.id).where(PhotoSide.photo_id.in_(photo_ids))))
    near |= set(side_ids)
    albums = set(db.scalars(select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id.in_(photo_ids))))
    albums |= set(db.scalars(select(Album.id).where(Album.cover_side_id.in_(near))))
    _lock_rows(db, Album, albums)
    if strict and (problem := _locked(db, sorted(photo_ids), sorted(side_ids))[2]):
        return problem
    photos = [p.id for p in _lock_rows(db, Photo, photo_ids) if due(p.deleted_at)]
    sides = {s.id for s in _lock_rows(db, PhotoSide, side_ids) if due(s.discarded_at)}
    sides |= set(db.scalars(select(PhotoSide.id).where(PhotoSide.photo_id.in_(photos))))
    file_ids = set(db.scalars(select(PhotoSide.source_file_id).where(PhotoSide.id.in_(sides))))
    sha256s = {
        h
        for h in db.scalars(select(SourceFile.sha256).where(SourceFile.id.in_(file_ids)))
        if h is not None
    }
    db.execute(
        update(Album)
        .where(Album.cover_side_id.in_(sides))
        .values(cover_side_id=None, version=Album.version + 1)
    )
    for table in (ChangeLog, PhotoTag, AlbumPhoto):
        db.execute(delete(table).where(table.photo_id.in_(photos)))
    db.execute(
        delete(Job).where(
            Job.type == "previews.render",
            Job.state == "queued",
            Job.payload["side_id"].as_string().in_([str(s) for s in sides]),
        )
    )
    db.execute(delete(PhotoSide).where(PhotoSide.id.in_(sides)))
    db.execute(delete(Photo).where(Photo.id.in_(photos)))
    still_used = select(PhotoSide.source_file_id).where(PhotoSide.source_file_id.in_(file_ids))
    db.execute(
        delete(SourceFile).where(SourceFile.id.in_(file_ids), SourceFile.id.not_in(still_used))
    )
    db.commit()
    delete_unreferenced_files(db, data_dir, sha256s, sides, now=now.timestamp())
    return None


def purge_expired(db: Session, data_dir: Path, now: datetime) -> None:
    cutoff = now - RETENTION
    photos = list(db.scalars(select(Photo.id).where(Photo.deleted_at <= cutoff)))
    sides = list(db.scalars(select(PhotoSide.id).where(PhotoSide.discarded_at <= cutoff)))
    batches: list[tuple[list[UUID], list[UUID]]] = [
        (photos[i : i + BATCH], []) for i in range(0, len(photos), BATCH)
    ]
    batches += [([], sides[i : i + BATCH]) for i in range(0, len(sides), BATCH)]
    for photo_ids, side_ids in batches:
        try:
            purge(db, data_dir, now, photo_ids, side_ids, cutoff=cutoff)
        except Exception:
            log.exception("trash purge batch failed")
            db.rollback()
    # what the batches could not remove (files newer than an hour at their time) goes now
    sweep_orphan_originals(db, data_dir, now=now.timestamp())


def schedule(db: Session, run_after: datetime) -> None:
    # one key per day: the running job holds its own key, so the next run needs another
    enqueue(
        db,
        "trash.purge",
        {},
        priority=Priority.MAINTENANCE,
        dedupe_key=f"trash.purge:{run_after.date()}",
        run_after=run_after,
    )


def run_purge(engine: Engine, data_dir: Path, now: datetime) -> None:
    # the next run is queued first, so a failing purge does not end the chain
    with Session(engine) as db, db.begin():
        schedule(db, now + timedelta(days=1))
    with Session(engine) as db:
        purge_expired(db, data_dir, now)


@register("trash.purge")
def purge_job(_: dict[str, Any]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        run_purge(engine, settings.data_dir, utcnow())
    finally:
        engine.dispose()
