import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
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
    """Existing tags by `name_key`, missing ones created; the same name twice gives one tag."""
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
        # shortcut: a tag deleted while a request attaches it is skipped here, last write wins
        found = _existing(db, keys)
    return list(found.values())


def _set_albums(photo: Photo, album_ids: list[Any]) -> None:
    db = _db(photo)
    wanted = {uuid.UUID(str(a)) for a in album_ids}
    if wanted - set(db.scalars(select(Album.id).where(Album.id.in_(wanted)))):
        raise LookupError("album does not exist")
    rows = {
        r.album_id: r for r in db.scalars(select(AlbumPhoto).where(AlbumPhoto.photo_id == photo.id))
    }
    sides = select(PhotoSide.id).where(PhotoSide.photo_id == photo.id)
    for album_id, row in rows.items():
        if album_id not in wanted:
            db.delete(row)
            # a cover may only be a photo that is in the album
            db.execute(
                update(Album)
                .where(Album.id == album_id, Album.cover_side_id.in_(sides))
                .values(cover_side_id=None, version=Album.version + 1)
            )
    for album_id in sorted(wanted - rows.keys()):
        last = db.scalar(
            select(func.max(AlbumPhoto.position)).where(AlbumPhoto.album_id == album_id)
        )
        db.add(
            AlbumPhoto(
                album_id=album_id, photo_id=photo.id, position=0 if last is None else last + 1
            )
        )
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
        photo.tags = resolve_tags(_db(photo), value)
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
