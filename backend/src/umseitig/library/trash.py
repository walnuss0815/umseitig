import logging
import math
from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from umseitig.ai.rows import delete_ai_rows
from umseitig.analysis.pairs import clear_side_references, delete_pairs
from umseitig.analysis.schedule import schedule_search
from umseitig.config import get_settings
from umseitig.db import lock_rows, make_engine
from umseitig.imports.check import _lock_file
from umseitig.imports.sessions import (
    _lock_session,
    _pair_load_rows,
    _reset,
    _settle,
    _show_clean,
    delete_photos,
)
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.library import duplicates
from umseitig.library.history import join_album
from umseitig.library.schemas import KeptChange
from umseitig.models import (
    Album,
    AlbumPhoto,
    ExportItem,
    ImportLoad,
    ImportSession,
    Photo,
    PhotoSide,
    SourceFile,
    User,
)
from umseitig.models import now as utcnow
from umseitig.storage.cleanup import (
    delete_unreferenced_files,
    delete_unused_source_files,
    sweep_orphan_originals,
)
from umseitig.storage.previews import drop_queued_renders

log = logging.getLogger(__name__)

RETENTION = timedelta(days=30)
BATCH = 500

# status, code, photo_ids, side_ids
Problem = tuple[int, str, list[UUID], list[UUID]]


def days_left(at: datetime, now: datetime) -> int:
    return max(0, math.ceil((at + RETENTION - now).total_seconds() / 86400))


def _locked(
    db: Session, photo_ids: Sequence[UUID], side_ids: Sequence[UUID]
) -> tuple[list[Photo], list[PhotoSide], Problem | None]:
    """The rows asked for, if they all are in the trash; else what is wrong, with the ids."""
    photos = {p.id: p for p in lock_rows(db, Photo, photo_ids)}
    sides = {s.id: s for s in lock_rows(db, PhotoSide, side_ids)}
    with_front = set(
        db.scalars(
            select(PhotoSide.photo_id).where(
                PhotoSide.photo_id.in_(list(photos)), PhotoSide.kind == "front"
            )
        )
    )
    missing = (
        [i for i in photo_ids if i not in with_front],
        [i for i in side_ids if i not in sides],
    )
    if any(missing):
        return [], [], (404, "not_found", *missing)
    live = (
        [i for i in photo_ids if photos[i].deleted_at is None],
        [i for i in side_ids if sides[i].discarded_at is None],
    )
    if any(live):
        return [], [], (409, "not_in_trash", *live)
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
        join_album(db, album_id, [photo.id])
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


def restore(
    db: Session, user: User, photo_ids: Sequence[UUID], side_ids: Sequence[UUID]
) -> tuple[Problem | None, list[KeptChange]]:
    """Brings photos back to the grid and discarded images back to their import.

    A discarded image becomes pending again and its load is paired anew while the session is not
    closed. In a closed session, and for a file without session, the photos are already visible
    and may be edited, so the image becomes a photo of its own instead.

    A photo that a merge put in the trash undoes the merge: its back moves back, the keeper gets
    its old values back, and the pair is open again. What the keeper changed since stays, and is
    returned.
    """
    # shortcut: restore locks session, photos, then albums (when re-pairing), against the order of
    # the purge, so a concurrent album edit can rarely end in a deadlock error; lock the albums
    # first if that is ever seen. The albums of an undone merge are locked first.
    planned = duplicates.merged_into(
        db, list(db.scalars(select(Photo).where(Photo.id.in_(list(photo_ids)))))
    )
    duplicates.lock_albums_for_undo(db, list(planned.values()))
    planned_keys = {(i, duplicates.keeper_of(p)) for i, p in planned.items()}  # before the re-read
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
    # the keepers are locked with the photos, in one ascending call
    lock_rows(db, Photo, [*photo_ids, *(keeper for _, keeper in planned_keys)])
    photos, sides, problem = _locked(db, photo_ids, side_ids)
    if problem:
        return problem, []
    merges = duplicates.merged_into(db, photos, lock=True)  # before deleted_at goes
    changed = {(i, duplicates.keeper_of(p)) for i, p in merges.items()} ^ planned_keys
    if changed:  # a merge or an undo ran while this one waited for its locks
        return (409, "version_conflict", sorted({i for i, _ in changed}), []), []
    ordered, waiting = duplicates.order_undo(db, merges, {p.id for p in photos})
    if waiting:
        return (409, "merged_since", waiting, []), []
    for photo in photos:
        photo.deleted_at = photo.deleted_by = None
        photo.searched_side_id = photo.searched_version = None  # photos came while it was away
        photo.version += 1
    for side in sides:
        side.discarded_at = side.discarded_by = None
    db.flush()
    by_id = {p.id: p for p in photos}
    kept = [k for i, pair in ordered if (k := duplicates.undo_merge(db, user, pair, by_id[i]))]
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
    schedule_search(db)  # a restored photo may have a twin again
    return None, kept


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
    lock_rows(db, Album, albums)
    if strict and (problem := _locked(db, sorted(photo_ids), sorted(side_ids))[2]):
        return problem
    photos = [p.id for p in lock_rows(db, Photo, photo_ids) if due(p.deleted_at)]
    sides = {s.id for s in lock_rows(db, PhotoSide, side_ids) if due(s.discarded_at)}
    sides |= set(db.scalars(select(PhotoSide.id).where(PhotoSide.photo_id.in_(photos))))
    file_ids = set(db.scalars(select(PhotoSide.source_file_id).where(PhotoSide.id.in_(sides))))
    db.execute(
        update(Album)
        .where(Album.cover_side_id.in_(sides))
        .values(cover_side_id=None, version=Album.version + 1)
    )
    drop_queued_renders(db, sides)
    delete_pairs(db, photos)  # pairs point at the photo's sides, which go first
    clear_side_references(db, sides)  # also those of pairs that stay
    delete_ai_rows(db, photo_ids=photos, side_ids=sides)  # readings point at the sides
    db.execute(delete(PhotoSide).where(PhotoSide.id.in_(sides)))
    # the export records stay for their counts, without what could identify the photo
    db.execute(
        update(ExportItem)
        .where(ExportItem.photo_id.in_(photos))
        .values(album_name=None, file_name=None, remote_id=None, error=None)
        .execution_options(synchronize_session=False)
    )
    delete_photos(db, photos)
    sha256s = delete_unused_source_files(db, file_ids)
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
