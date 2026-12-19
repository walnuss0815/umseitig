import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from umseitig.models import AlbumPhoto, ChangeLog, Photo, PhotoSide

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


def _side(photo: Photo, kind: str) -> PhotoSide | None:
    return _db(photo).scalar(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == kind)
    )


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
            side = _side(photo, kind)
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
    elif field in ("front.rotation", "back.rotation", "front.crop", "back.crop"):
        kind, attribute = field.split(".")
        side = _side(photo, kind)
        if side is None:
            raise LookupError(f"photo has no {kind} side")
        setattr(side, attribute, value)
    else:
        raise ValueError(f"cannot apply field {field!r}")
