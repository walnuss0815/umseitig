import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.imports.schemas import AlbumName
from umseitig.library.dates import parse_date, period_of
from umseitig.library.history import field_value, log_change
from umseitig.models import (
    Album,
    AlbumPhoto,
    ImportSession,
    Photo,
    PhotoSide,
    SourceFile,
    User,
)
from umseitig.storage.cleanup import delete_unreferenced_files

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


class AlbumOut(BaseModel):
    id: uuid.UUID
    name: str
    period_text: str | None
    period_start: date | None
    period_end: date | None
    cover_side_id: uuid.UUID | None
    cover_edit_version: int | None
    photo_count: int
    dated_count: int


class AlbumDetail(AlbumOut):
    description: str | None
    notes: str | None
    place_name: str | None
    latitude: float | None
    longitude: float | None
    envelope_side_id: uuid.UUID | None
    chosen_cover_side_id: uuid.UUID | None
    version: int


def _covers(db: Session, albums: list[Album]) -> dict[uuid.UUID, tuple[uuid.UUID, int]]:
    """Chosen cover, else envelope, else the front of the first photo in grid order."""
    wanted = {i for a in albums for i in (a.cover_side_id, a.envelope_side_id) if i}
    usable = {
        s.id: s
        for s in db.scalars(
            select(PhotoSide)
            .outerjoin(Photo, Photo.id == PhotoSide.photo_id)
            .where(
                PhotoSide.id.in_(wanted),
                or_(PhotoSide.kind == "envelope", and_(*SHOWN)),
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
        .where(AlbumPhoto.album_id.in_([a.id for a in albums]), *SHOWN)
        .subquery()
    )
    first = {
        row.album_id: (row.side_id, row.edit_version)
        for row in db.execute(select(ranked).where(ranked.c.n == 1))
    }
    covers = {}
    for album in albums:
        side = next(
            (usable[i] for i in (album.cover_side_id, album.envelope_side_id) if i in usable), None
        )
        if side:
            covers[album.id] = (side.id, side.edit_version)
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
    covers = _covers(db, albums)
    return {
        a.id: AlbumOut(
            id=a.id,
            name=a.name,
            period_text=a.period_text,
            period_start=a.period_start,
            period_end=a.period_end,
            cover_side_id=covers[a.id][0] if a.id in covers else None,
            cover_edit_version=covers[a.id][1] if a.id in covers else None,
            photo_count=counts.get(a.id, (0, 0))[0],
            dated_count=counts.get(a.id, (0, 0))[1],
        )
        for a in albums
    }


def _detail(db: Session, album: Album) -> AlbumDetail:
    summary = _summaries(db, [album])[album.id]
    return AlbumDetail(
        **summary.model_dump(),
        description=album.description,
        notes=album.notes,
        place_name=album.place_name,
        latitude=album.latitude,
        longitude=album.longitude,
        envelope_side_id=album.envelope_side_id,
        chosen_cover_side_id=album.cover_side_id,
        version=album.version,
    )


def _lock_album(db: Session, album_id: uuid.UUID) -> Album:
    """A no-op UPDATE takes the write lock on both databases before anything is read."""
    db.execute(
        update(Album)
        .where(Album.id == album_id)
        .values(version=Album.version, updated_at=Album.updated_at)
        .execution_options(synchronize_session=False)
    )
    album = db.scalars(
        select(Album).where(Album.id == album_id).execution_options(populate_existing=True)
    ).first()
    if album is None:
        raise HTTPException(status_code=404, detail="not_found")
    return album


def _apply(album: Album, body: AlbumFields) -> None:
    for field in body.model_fields_set - {"period_text"}:
        if field in AlbumFields.model_fields:
            setattr(album, field, getattr(body, field))
    if "period_text" in body.model_fields_set:
        _set_period(album, body.period_text)
    if (album.latitude is None) != (album.longitude is None):
        raise HTTPException(status_code=422, detail="invalid_place")


def _set_period(album: Album, text: str | None) -> None:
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
    return _detail(db, album)


@router.get("/{album_id}")
def get_album(album_id: uuid.UUID, _: Viewer, db: DbSession) -> AlbumDetail:
    album = db.get(Album, album_id)
    if album is None:
        raise HTTPException(status_code=404, detail="not_found")
    return _detail(db, album)


@router.patch("/{album_id}", response_model=AlbumDetail, responses={409: {"model": AlbumDetail}})
def patch_album(
    album_id: uuid.UUID, body: AlbumPatch, _: Editor, db: DbSession
) -> AlbumDetail | JSONResponse:
    album = _lock_album(db, album_id)
    if album.version != body.version:
        content = {
            "detail": "version_conflict",
            "current": _detail(db, album).model_dump(mode="json"),
        }
        return JSONResponse(status_code=409, content=content)
    if "name" in body.model_fields_set and body.name is None:
        raise HTTPException(status_code=422, detail="invalid_name")
    _apply(album, body)
    if body.name is not None:
        album.name = body.name
    if "cover_side_id" in body.model_fields_set:
        if body.cover_side_id is not None and not _may_cover(db, album, body.cover_side_id):
            raise HTTPException(status_code=422, detail="invalid_cover")
        album.cover_side_id = body.cover_side_id
    album.version += 1
    db.flush()
    return _detail(db, album)


def _may_cover(db: Session, album: Album, side_id: uuid.UUID) -> bool:
    if side_id == album.envelope_side_id:
        return True
    front_in_album = (
        select(PhotoSide.id)
        .join(AlbumPhoto, AlbumPhoto.photo_id == PhotoSide.photo_id)
        .where(PhotoSide.id == side_id, PhotoSide.kind == "front", AlbumPhoto.album_id == album.id)
    )
    return db.scalar(front_in_album) is not None


@router.delete("/{album_id}", status_code=204)
def delete_album(album_id: uuid.UUID, _: Editor, db: DbSession, request: Request) -> None:
    album = _lock_album(db, album_id)
    envelope = db.get(PhotoSide, album.envelope_side_id) if album.envelope_side_id else None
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
        source = db.get_one(SourceFile, envelope.source_file_id)
        db.delete(envelope)
        db.flush()
        if db.scalar(select(PhotoSide.id).where(PhotoSide.source_file_id == source.id)) is None:
            if source.sha256:
                sha256s.add(source.sha256)
            db.delete(source)
    db.commit()
    delete_unreferenced_files(db, request.app.state.settings.data_dir, sha256s, side_ids)


def _lock_photos(db: Session, photo_ids: list[uuid.UUID]) -> list[Photo]:
    ids = sorted(set(photo_ids))
    db.execute(
        update(Photo)
        .where(Photo.id.in_(ids))
        .values(version=Photo.version, updated_at=Photo.updated_at)
        .execution_options(synchronize_session=False)
    )
    photos = list(
        db.scalars(
            select(Photo)
            .where(Photo.id.in_(ids), Photo.deleted_at.is_(None))
            .order_by(Photo.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if len(photos) != len(ids):
        raise HTTPException(status_code=404, detail="not_found")
    return photos


@router.post("/{album_id}/photos")
def add_photos(album_id: uuid.UUID, body: PhotoIds, user: Editor, db: DbSession) -> ChangedOut:
    album = _lock_album(db, album_id)
    photos = _lock_photos(db, body.photo_ids)
    present = set(db.scalars(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album.id)))
    position = db.scalars(
        select(func.coalesce(func.max(AlbumPhoto.position), -1)).where(
            AlbumPhoto.album_id == album.id
        )
    ).one()
    batch = uuid.uuid7()
    added = [p for p in photos if p.id not in present]
    for photo in added:
        before = field_value(photo, "albums")
        position += 1
        db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=position))
        db.flush()
        log_change(db, photo.id, "albums", before, field_value(photo, "albums"), user.id, batch)
        photo.version += 1
    return ChangedOut(changed=len(added))


@router.delete("/{album_id}/photos")
def remove_photos(album_id: uuid.UUID, body: PhotoIds, user: Editor, db: DbSession) -> ChangedOut:
    album = _lock_album(db, album_id)
    photos = _lock_photos(db, body.photo_ids)
    present = set(db.scalars(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album.id)))
    batch = uuid.uuid7()
    removed = [p for p in photos if p.id in present]
    for photo in removed:
        before = field_value(photo, "albums")
        db.execute(
            delete(AlbumPhoto).where(
                AlbumPhoto.album_id == album.id, AlbumPhoto.photo_id == photo.id
            )
        )
        log_change(db, photo.id, "albums", before, field_value(photo, "albums"), user.id, batch)
        photo.version += 1
    if album.cover_side_id is not None and db.scalar(
        select(PhotoSide.id).where(
            PhotoSide.id == album.cover_side_id, PhotoSide.photo_id.in_([p.id for p in removed])
        )
    ):
        album.cover_side_id = None
        album.version += 1
    return ChangedOut(changed=len(removed))
