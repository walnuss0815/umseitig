import uuid
from collections import defaultdict
from collections.abc import Collection, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from umseitig.export import settings as export_settings
from umseitig.export.names import DEFAULT_PATTERN, NameInput, album_for, assign_names
from umseitig.jobs.queue import Priority, enqueue
from umseitig.library.photos import refuse
from umseitig.models import (
    Album,
    AlbumPhoto,
    ExportItem,
    ExportRun,
    ExportTarget,
    Photo,
    User,
    now,
)

MAX_PHOTOS = 5000
STATES = ("waiting", "sent", "done", "already_there", "skipped", "failed")
EXPORTED = ("done", "already_there")


def job_key(run_id: uuid.UUID) -> str:
    return f"export.run:{run_id}"


def enqueue_run(db: Session, run_id: uuid.UUID) -> None:
    enqueue(
        db,
        "export.run",
        {"run_id": str(run_id)},
        priority=Priority.EXPORT,
        dedupe_key=job_key(run_id),
    )


def select_photos(
    db: Session, photo_ids: Sequence[uuid.UUID] | None, album_id: uuid.UUID | None
) -> list[Photo]:
    """The photos asked for in grid order; an id that is not a visible photo is refused."""
    query = select(Photo).where(Photo.visible.is_(True), Photo.deleted_at.is_(None))
    if photo_ids is not None:
        wanted = set(photo_ids)
        found = list(db.scalars(query.where(Photo.id.in_(wanted))))
        if missing := wanted - {p.id for p in found}:
            raise refuse(422, "photos_not_found", photo_ids=sorted(str(i) for i in missing))
    else:
        assert album_id is not None  # noqa: S101  (the request model needs one of the two)
        if db.get(Album, album_id) is None:
            raise refuse(422, "album_not_found")
        found = list(
            db.scalars(
                query.join(AlbumPhoto, AlbumPhoto.photo_id == Photo.id)
                .where(AlbumPhoto.album_id == album_id)
                .limit(MAX_PHOTOS + 1)
            )
        )
        if len(found) > MAX_PHOTOS:
            raise refuse(422, "too_many_photos", limit=MAX_PHOTOS)
    if not found:
        raise refuse(422, "nothing_to_export")
    return sorted(found, key=lambda p: (p.date_value is None, p.date_value or p.scanned_at, p.id))


def already_exported(
    db: Session, target_id: uuid.UUID | None, photo_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    if target_id is None:
        return set()
    return set(
        db.scalars(
            select(ExportItem.photo_id)
            .join(ExportRun, ExportRun.id == ExportItem.run_id)
            .where(
                ExportRun.target_id == target_id,
                ExportItem.photo_id.in_(photo_ids),
                ExportItem.state.in_(EXPORTED),
            )
        )
    )


def _album_names(
    db: Session, photos: Sequence[Photo]
) -> tuple[dict[uuid.UUID, list[str]], dict[uuid.UUID, str]]:
    own: dict[uuid.UUID, list[str]] = defaultdict(list)
    rows = db.execute(
        select(AlbumPhoto.photo_id, Album.name)
        .join(Album, Album.id == AlbumPhoto.album_id)
        .where(AlbumPhoto.photo_id.in_([p.id for p in photos]))
    )
    for photo_id, name in rows:
        own[photo_id].append(name)
    origins = {p.origin_album_id for p in photos if p.origin_album_id}
    names = dict(db.execute(select(Album.id, Album.name).where(Album.id.in_(origins))).all())
    return own, names


def create_run(
    db: Session,
    user: User,
    target: ExportTarget,
    photos: Sequence[Photo],
    *,
    album_id: uuid.UUID | None,
    send_anyway: bool,
) -> ExportRun:
    """Saves the run with all its items, names planned up front, and queues its job."""
    language = export_settings.get_content_language(db)
    chosen = None
    if album_id is not None:
        album = db.get(Album, album_id)
        if album is None:
            raise refuse(422, "album_not_found")
        chosen = album.name
    run = ExportRun(
        target_id=target.id,
        started_by=user.id,
        template=export_settings.get_template(db),
        content_language=language,
        album_id=album_id,
    )
    db.add(run)
    db.flush()
    pattern = target.settings.get("pattern", DEFAULT_PATTERN)
    done = set() if send_anyway else already_exported(db, target.id, [p.id for p in photos])
    own, origin_names = _album_names(db, photos)
    albums = {
        photo.id: album_for(
            chosen=chosen,
            origin=origin_names.get(photo.origin_album_id) if photo.origin_album_id else None,
            albums=own[photo.id],
            language=language,
        )
        for photo in photos
    }
    # Immich files only what has an album: a photo without one lands in no album there
    unfiled = {
        p.id
        for p in photos
        if target.type == "immich"
        and not (
            chosen
            or (origin_names.get(p.origin_album_id) if p.origin_album_id else None)
            or own[p.id]
        )
    }
    # photos sent before take no number: the folder target counts on from what is already there
    named = {
        n.photo_id: n
        for n in assign_names(
            [
                NameInput(p.id, albums[p.id], p.date_value, p.scanned_at)
                for p in photos
                if p.id not in done
            ],
            pattern,
        )
    }
    for photo in photos:
        item = ExportItem(
            run_id=run.id,
            photo_id=photo.id,
            album_name=None if photo.id in unfiled else albums[photo.id],
            photo_version=photo.version,
        )
        if photo.id in done:
            item.state = "skipped"
        else:
            item.album_name = None if photo.id in unfiled else named[photo.id].folder
            item.file_name = named[photo.id].name
        db.add(item)
    if len(done) == len(photos):
        run.state, run.finished_at = "done", now()
    else:
        enqueue_run(db, run.id)
    db.flush()
    return run


def counts(db: Session, run_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    result = {run_id: dict.fromkeys(STATES, 0) for run_id in run_ids}
    rows = db.execute(
        select(ExportItem.run_id, ExportItem.state, func.count())
        .where(ExportItem.run_id.in_(run_ids))
        .group_by(ExportItem.run_id, ExportItem.state)
    )
    for run_id, state, number in rows:
        result[run_id][state] = number
    return result
