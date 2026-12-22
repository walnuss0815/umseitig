import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session

from umseitig.ai.rows import delete_ai_rows
from umseitig.ai.suggest import drop_period, queue_period, queue_photos
from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession, lock_rows
from umseitig.imports.schemas import AlbumName
from umseitig.library.dates import parse_date, period_of
from umseitig.library.history import join_album, leave_album, log_change
from umseitig.models import (
    Album,
    AlbumPhoto,
    ImportSession,
    Photo,
    PhotoSide,
    Reading,
    Suggestion,
    User,
)
from umseitig.places.backfill import queue_completion
from umseitig.storage.cleanup import delete_unreferenced_files, delete_unused_source_files
from umseitig.storage.previews import drop_queued_renders

router = APIRouter(prefix="/api/v1/albums")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Editor = Annotated[User, Depends(require_role(Role.editor))]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
SHOWN = (Photo.visible.is_(True), Photo.deleted_at.is_(None))


class AlbumFields(BaseModel):
    description: str | None = None
    notes: str | None = None
    period_text: Annotated[str | None, Field(max_length=200)] = None
    place_name: str | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None


class AlbumIn(AlbumFields):
    name: AlbumName


class AlbumPatch(AlbumFields):
    name: AlbumName | None = None
    cover_side_id: uuid.UUID | None = None
    version: int


class PhotoIds(BaseModel):
    photo_ids: Annotated[list[uuid.UUID], Field(max_length=1000)]


class ChangedOut(BaseModel):
    changed: int


class AlbumCover(BaseModel):
    side_id: uuid.UUID
    edit_version: int


class AlbumOut(BaseModel):
    id: uuid.UUID
    name: str
    period_text: str | None
    period_start: date | None
    period_end: date | None
    cover: AlbumCover | None
    photo_count: int
    dated_count: int
    # photos a model read (not only the rotation check) that have no open suggestion left
    reviewed_count: int


class AlbumDetail(AlbumOut):
    description: str | None
    notes: str | None
    place_name: str | None
    latitude: float | None
    longitude: float | None
    envelope_side_id: uuid.UUID | None
    # the cover chosen by hand; `cover` is the one shown
    cover_side_id: uuid.UUID | None
    version: int


class AlbumConflict(BaseModel):
    detail: Literal["version_conflict"]
    current: AlbumDetail


def _covers(db: Session, albums: list[Album]) -> dict[uuid.UUID, AlbumCover]:
    """Chosen cover, else envelope, else the front of the first photo in grid order."""
    ids = [a.id for a in albums]
    wanted = {i for a in albums for i in (a.cover_side_id, a.envelope_side_id) if i}
    # a front counts only while its photo is in that album and shown; the envelope has no photo
    usable: dict[tuple[uuid.UUID, uuid.UUID | None], PhotoSide] = {
        (side.id, album_id): side
        for side, album_id in db.execute(
            select(PhotoSide, AlbumPhoto.album_id)
            .outerjoin(Photo, Photo.id == PhotoSide.photo_id)
            .outerjoin(AlbumPhoto, AlbumPhoto.photo_id == Photo.id)
            .where(
                PhotoSide.id.in_(wanted),
                or_(
                    PhotoSide.kind == "envelope",
                    and_(PhotoSide.kind == "front", AlbumPhoto.album_id.in_(ids), *SHOWN),
                ),
            )
        )
    }
    ranked = (
        select(
            AlbumPhoto.album_id.label("album_id"),
            PhotoSide.id.label("side_id"),
            PhotoSide.edit_version.label("edit_version"),
            func.row_number()
            .over(
                partition_by=AlbumPhoto.album_id,
                order_by=(Photo.date_value.is_(None), Photo.date_value, Photo.scanned_at, Photo.id),
            )
            .label("n"),
        )
        .join(Photo, Photo.id == AlbumPhoto.photo_id)
        .join(PhotoSide, and_(PhotoSide.photo_id == Photo.id, PhotoSide.kind == "front"))
        .where(AlbumPhoto.album_id.in_(ids), *SHOWN)
        .subquery()
    )
    first = {
        row.album_id: AlbumCover(side_id=row.side_id, edit_version=row.edit_version)
        for row in db.execute(select(ranked).where(ranked.c.n == 1))
    }
    covers = {}
    for album in albums:
        chosen, envelope = album.cover_side_id, album.envelope_side_id
        side = usable.get((chosen, album.id)) if chosen else None
        side = side or (usable.get((envelope, None)) if envelope else None)
        if side:
            covers[album.id] = AlbumCover(side_id=side.id, edit_version=side.edit_version)
        elif album.id in first:
            covers[album.id] = first[album.id]
    return covers


def _summaries(db: Session, albums: list[Album]) -> dict[uuid.UUID, AlbumOut]:
    counts = {
        row.album_id: (row.n, row.dated)
        for row in db.execute(
            select(
                AlbumPhoto.album_id.label("album_id"),
                func.count().label("n"),
                func.count(Photo.date_value).label("dated"),
            )
            .join(Photo, Photo.id == AlbumPhoto.photo_id)
            .where(AlbumPhoto.album_id.in_([a.id for a in albums]), *SHOWN)
            .group_by(AlbumPhoto.album_id)
        )
    }
    read = exists().where(
        Reading.side_id == PhotoSide.id,
        PhotoSide.photo_id == Photo.id,
        Reading.task != "orientation",
        Reading.result.is_not(None),
    )
    open_ = exists().where(Suggestion.photo_id == Photo.id, Suggestion.state == "open")
    reviewed = {
        album_id: n
        for album_id, n in db.execute(
            select(AlbumPhoto.album_id, func.count())
            .join(Photo, Photo.id == AlbumPhoto.photo_id)
            .where(AlbumPhoto.album_id.in_([a.id for a in albums]), *SHOWN, read, ~open_)
            .group_by(AlbumPhoto.album_id)
        )
    }
    covers = _covers(db, albums)
    return {
        a.id: AlbumOut(
            id=a.id,
            name=a.name,
            period_text=a.period_text,
            period_start=a.period_start,
            period_end=a.period_end,
            cover=covers.get(a.id),
            photo_count=counts.get(a.id, (0, 0))[0],
            dated_count=counts.get(a.id, (0, 0))[1],
            reviewed_count=reviewed.get(a.id, 0),
        )
        for a in albums
    }


def album_detail(db: Session, album: Album) -> AlbumDetail:
    summary = _summaries(db, [album])[album.id]
    return AlbumDetail(
        **summary.model_dump(),
        description=album.description,
        notes=album.notes,
        place_name=album.place_name,
        latitude=album.latitude,
        longitude=album.longitude,
        envelope_side_id=album.envelope_side_id,
        cover_side_id=album.cover_side_id,
        version=album.version,
    )


def lock_album(db: Session, album_id: uuid.UUID) -> Album:
    """A no-op UPDATE takes the write lock on both databases before anything is read.

    Lock order everywhere: the album first, then its photos in ascending id order. The album
    write also holds SQLite's single write lock, so the photo locks need no update of their own.
    """
    db.execute(
        update(Album)
        .where(Album.id == album_id)
        .values(version=Album.version, updated_at=Album.updated_at)
        .execution_options(synchronize_session=False)
    )
    # the real row lock also makes concurrent album_photo inserts (KEY SHARE) wait on PostgreSQL
    album = db.scalars(
        select(Album)
        .where(Album.id == album_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if album is None:
        raise HTTPException(status_code=404, detail="not_found")
    return album


def _apply(album: Album, body: AlbumFields) -> None:
    for field in body.model_fields_set - {"period_text"}:
        if field in AlbumFields.model_fields:
            setattr(album, field, getattr(body, field))
    if "period_text" in body.model_fields_set:
        set_period(album, body.period_text)
    if (album.latitude is None) != (album.longitude is None):
        raise HTTPException(status_code=422, detail="invalid_place")


def _complete(db: Session, album: Album) -> None:
    if album.place_name and album.latitude is None:
        queue_completion(db, album)


def set_period(album: Album, text: str | None) -> None:
    text = (text or "").strip()
    if not text:
        album.period_text = album.period_start = album.period_end = None
        return
    parsed = parse_date(text, today=datetime.now(UTC).date())
    if parsed.error:
        raise HTTPException(status_code=422, detail=parsed.error)
    period = period_of(parsed)
    album.period_text, album.period_start, album.period_end = text, period.start, period.end


@router.get("")
def list_albums(_: Viewer, db: DbSession) -> list[AlbumOut]:
    albums = list(
        db.scalars(
            select(Album).order_by(Album.period_start.is_(None), Album.period_start, Album.name)
        )
    )
    summaries = _summaries(db, albums)
    return [summaries[a.id] for a in albums]


@router.post("", status_code=201)
def create_album(body: AlbumIn, _: Editor, db: DbSession) -> AlbumDetail:
    album = Album(name=body.name)
    _apply(album, body)
    db.add(album)
    db.flush()
    _complete(db, album)
    return album_detail(db, album)


@router.get("/{album_id}")
def get_album(album_id: uuid.UUID, _: Viewer, db: DbSession) -> AlbumDetail:
    album = db.get(Album, album_id)
    if album is None:
        raise HTTPException(status_code=404, detail="not_found")
    return album_detail(db, album)


@router.patch("/{album_id}", response_model=AlbumDetail, responses={409: {"model": AlbumConflict}})
def patch_album(
    album_id: uuid.UUID, body: AlbumPatch, _: Editor, db: DbSession
) -> AlbumDetail | JSONResponse:
    album = lock_album(db, album_id)
    if album.version != body.version:
        content = {
            "detail": "version_conflict",
            "current": album_detail(db, album).model_dump(mode="json"),
        }
        return JSONResponse(status_code=409, content=content)
    if "name" in body.model_fields_set and body.name is None:
        raise HTTPException(status_code=422, detail="invalid_name")
    period = album.period_text
    place = (album.place_name, album.latitude, album.longitude)
    _apply(album, body)
    if body.name is not None:
        album.name = body.name
    if "cover_side_id" in body.model_fields_set:
        if body.cover_side_id is not None and not _may_cover(db, album, body.cover_side_id):
            raise HTTPException(status_code=422, detail="invalid_cover")
        album.cover_side_id = body.cover_side_id
    changed = (album.place_name, album.latitude, album.longitude) != place
    album.version += 1
    db.flush()
    if changed:
        _complete(db, album)
    if album.period_text != period:
        queue_period(db, album)  # its photos may be dated by the new period
    return album_detail(db, album)


def _may_cover(db: Session, album: Album, side_id: uuid.UUID) -> bool:
    if side_id == album.envelope_side_id:
        return True
    front_in_album = (
        select(PhotoSide.id)
        .join(Photo, Photo.id == PhotoSide.photo_id)
        .join(AlbumPhoto, AlbumPhoto.photo_id == Photo.id)
        .where(
            PhotoSide.id == side_id,
            PhotoSide.kind == "front",
            AlbumPhoto.album_id == album.id,
            *SHOWN,
        )
    )
    return db.scalar(front_in_album) is not None


def _lock_shown(db: Session, photo_ids: list[uuid.UUID]) -> list[Photo]:
    ids = set(photo_ids)
    photos = [p for p in lock_rows(db, Photo, ids) if p.visible and p.deleted_at is None]
    if len(photos) != len(ids):
        raise HTTPException(status_code=404, detail="not_found")
    return photos


def _memberships(db: Session, photos: list[Photo]) -> dict[uuid.UUID, list[str]]:
    """Each photo's albums as `field_value(photo, "albums")` reports them, in one query."""
    found: dict[uuid.UUID, list[str]] = {p.id: [] for p in photos}
    rows = db.execute(
        select(AlbumPhoto.photo_id, AlbumPhoto.album_id).where(AlbumPhoto.photo_id.in_(list(found)))
    )
    for photo_id, album_id in rows:
        found[photo_id].append(str(album_id))
    return {photo_id: sorted(ids) for photo_id, ids in found.items()}


def _record(
    db: Session,
    user: User,
    photos: list[Photo],
    before: dict[uuid.UUID, list[str]],
    album_id: uuid.UUID,
    *,
    adding: bool,
) -> None:
    key, batch = str(album_id), uuid.uuid7()
    for photo in photos:
        old = before[photo.id]
        new = sorted([*old, key]) if adding else [i for i in old if i != key]
        log_change(db, photo.id, "albums", old, new, user.id, batch)
        photo.version += 1


@router.delete("/{album_id}", status_code=204)
def delete_album(album_id: uuid.UUID, user: Editor, db: DbSession, request: Request) -> None:
    album = lock_album(db, album_id)
    members = db.scalars(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album.id))
    photos = lock_rows(db, Photo, members)
    _record(db, user, photos, _memberships(db, photos), album.id, adding=False)
    envelope = db.get(PhotoSide, album.envelope_side_id) if album.envelope_side_id else None
    delete_ai_rows(db, album_ids=[album.id])
    for clear in (
        update(Photo).where(Photo.origin_album_id == album.id).values(origin_album_id=None),
        update(ImportSession).where(ImportSession.album_id == album.id).values(album_id=None),
        delete(AlbumPhoto).where(AlbumPhoto.album_id == album.id),
    ):
        db.execute(clear.execution_options(synchronize_session=False))
    db.delete(album)
    db.flush()
    sha256s: set[str] = set()
    side_ids: set[uuid.UUID] = set()
    if envelope is not None:
        side_ids.add(envelope.id)
        drop_queued_renders(db, side_ids)
        delete_ai_rows(db, side_ids=[envelope.id])
        db.delete(envelope)
        db.flush()
        sha256s = delete_unused_source_files(db, [envelope.source_file_id])
    db.commit()
    delete_unreferenced_files(db, request.app.state.settings.data_dir, sha256s, side_ids)


@router.post("/{album_id}/photos")
def add_photos(album_id: uuid.UUID, body: PhotoIds, user: Editor, db: DbSession) -> ChangedOut:
    album = lock_album(db, album_id)
    photos = _lock_shown(db, body.photo_ids)
    before = _memberships(db, photos)
    added = [p for p in photos if str(album.id) not in before[p.id]]
    join_album(db, album.id, [p.id for p in added])
    _record(db, user, added, before, album.id, adding=True)
    queue_photos(db, album, [p.id for p in added])  # the album's period may date them
    return ChangedOut(changed=len(added))


@router.delete("/{album_id}/photos")
def remove_photos(album_id: uuid.UUID, body: PhotoIds, user: Editor, db: DbSession) -> ChangedOut:
    album = lock_album(db, album_id)
    photos = _lock_shown(db, body.photo_ids)
    before = _memberships(db, photos)
    removed = [p for p in photos if str(album.id) in before[p.id]]
    leave_album(db, album.id, [p.id for p in removed])
    _record(db, user, removed, before, album.id, adding=False)
    drop_period(db, album, [p.id for p in removed])
    queue_photos(db, album, [p.id for p in removed])
    return ChangedOut(changed=len(removed))
