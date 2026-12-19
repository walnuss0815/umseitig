import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from umseitig.models import Album, AlbumPhoto, ChangeLog, Photo, PhotoSide, Tag

TEXT_FIELDS = ("own_description", "back_text", "back_names", "caption")


def log_change(
    db: Session,
    photo_id: uuid.UUID,
    field: str,
    old: Any,
    new: Any,
    user_id: uuid.UUID | None,
    batch_id: uuid.UUID | None = None,
) -> None:
    if old == new:
        return
    db.add(
        ChangeLog(
            photo_id=photo_id,
            field=field,
            old_value=old,
            new_value=new,
            changed_by=user_id,
            batch_id=batch_id,
        )
    )


def _db(photo: Photo) -> Session:
    db = object_session(photo)
    if db is None:
        raise RuntimeError("photo is not attached to a session")
    return db


def side_of(photo: Photo, kind: str) -> PhotoSide | None:
    return _db(photo).scalar(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == kind)
    )


def tag_key(name: str) -> str:
    return name.casefold().strip()


def _insert(db: Session) -> Any:
    return postgresql_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert


def _existing(db: Session, keys: Iterable[str]) -> dict[str, Tag]:
    rows = db.scalars(
        select(Tag).where(Tag.name_key.in_(set(keys))).execution_options(populate_existing=True)
    )
    return {t.name_key: t for t in rows}


def resolve_tags(db: Session, names: list[str]) -> list[Tag]:
    """Existing tags by `name_key`, missing ones created; the same name twice gives one tag.

    A tag deleted after it was read here makes the link insert fail: `set_tags` answers that.
    """
    keys: dict[str, str] = {}
    for name in names:
        if name.strip():
            keys.setdefault(tag_key(name), name.strip())  # the first spelling names a new tag
    found = _existing(db, keys)
    missing = sorted(keys.keys() - found.keys())
    if missing:
        # sorted, and a lost race is no error: the other request's tag is read back below
        db.execute(
            _insert(db)(Tag)
            .values([{"id": uuid.uuid7(), "name": keys[k], "name_key": k} for k in missing])
            .on_conflict_do_nothing(index_elements=["name_key"])
        )
        found = _existing(db, keys)
    return list(found.values())


def set_tags(photo: Photo, names: list[str]) -> None:
    db = _db(photo)
    db.flush()  # so only the link insert below can fail as a deleted tag
    photo.tags = resolve_tags(db, names)
    try:
        db.flush()
    except IntegrityError:  # a tag was deleted since resolve_tags read it
        raise HTTPException(status_code=409, detail="tag_gone") from None


def join_album(db: Session, album_id: uuid.UUID, photo_ids: Sequence[uuid.UUID]) -> None:
    """Appends the photos to the album in the given order.

    Callers hold the album's lock, or accept duplicate positions when two joins race.
    """
    top = db.scalar(select(func.max(AlbumPhoto.position)).where(AlbumPhoto.album_id == album_id))
    db.add_all(
        AlbumPhoto(album_id=album_id, photo_id=photo_id, position=position)
        for position, photo_id in enumerate(photo_ids, start=0 if top is None else top + 1)
    )


def leave_album(db: Session, album_id: uuid.UUID, photo_ids: Sequence[uuid.UUID]) -> None:
    """Takes the photos out of the album. A cover may only be a photo in the album, so one that
    is a side of these photos is cleared, and the album's version moves with it."""
    db.execute(
        delete(AlbumPhoto).where(
            AlbumPhoto.album_id == album_id, AlbumPhoto.photo_id.in_(photo_ids)
        )
    )
    sides = select(PhotoSide.id).where(PhotoSide.photo_id.in_(photo_ids))
    db.execute(
        update(Album)
        .where(Album.id == album_id, Album.cover_side_id.in_(sides))
        .values(cover_side_id=None, version=Album.version + 1)
    )


def _set_albums(photo: Photo, album_ids: list[Any]) -> None:
    db = _db(photo)
    wanted = {uuid.UUID(str(a)) for a in album_ids}
    if wanted - set(db.scalars(select(Album.id).where(Album.id.in_(wanted)))):
        raise LookupError("album does not exist")
    current = set(db.scalars(select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo.id)))
    for album_id in sorted(current - wanted):
        leave_album(db, album_id, [photo.id])
    for album_id in sorted(wanted - current):
        join_album(db, album_id, [photo.id])
    db.flush()


def field_value(photo: Photo, field: str) -> Any:
    if field in TEXT_FIELDS:
        return getattr(photo, field)
    match field:
        case "date":
            return {
                "value": photo.date_value.isoformat() if photo.date_value else None,
                "precision": photo.date_precision,
                "approximate": photo.date_approximate,
                "text": photo.date_text,
            }
        case "place":
            return {
                "name": photo.place_name,
                "latitude": photo.latitude,
                "longitude": photo.longitude,
            }
        case "tags":
            return [t.name for t in sorted(photo.tags, key=lambda t: t.name_key)]
        case "albums":
            ids = _db(photo).scalars(
                select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo.id)
            )
            return sorted(str(album_id) for album_id in ids)
        case "front.rotation" | "back.rotation" | "front.crop" | "back.crop":
            kind, attribute = field.split(".")
            side = side_of(photo, kind)
            return getattr(side, attribute) if side else None
    raise ValueError(f"unknown field {field!r}")


def apply_field_value(photo: Photo, field: str, value: Any) -> None:
    if field in TEXT_FIELDS:
        setattr(photo, field, value)
    elif field == "date":
        photo.date_value = datetime.fromisoformat(value["value"]) if value["value"] else None
        photo.date_precision = value["precision"]
        photo.date_approximate = value["approximate"]
        photo.date_text = value["text"]
    elif field == "place":
        photo.place_name = value["name"]
        photo.latitude = value["latitude"]
        photo.longitude = value["longitude"]
    elif field == "tags":
        set_tags(photo, value)
    elif field == "albums":
        _set_albums(photo, value)
    elif field in ("front.rotation", "back.rotation", "front.crop", "back.crop"):
        kind, attribute = field.split(".")
        side = side_of(photo, kind)
        if side is None:
            raise LookupError(f"photo has no {kind} side")
        setattr(side, attribute, value)
    else:
        raise ValueError(f"cannot apply field {field!r}")
