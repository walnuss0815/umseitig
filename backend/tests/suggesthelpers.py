from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.modelhelpers import MODEL, add_photo
from umseitig.ai import suggest
from umseitig.config import Settings
from umseitig.models import (
    Album,
    AlbumPhoto,
    CustomPlace,
    FieldOrigin,
    Photo,
    PhotoSide,
    Reading,
    Suggestion,
)

TODAY = date(2026, 12, 20)
OTHER_MODEL = "qwen-3.5-4b"
NO_PLACES = Path("/nonexistent/places.sqlite")


@dataclass
class Setup:
    photo: Photo
    front: PhotoSide
    back: PhotoSide


def make_photo(
    db: Session, settings: Settings, *, album: Album | None = None, **fields: Any
) -> Setup:
    photo, front, back = add_photo(db, settings)
    for name, value in fields.items():
        setattr(photo, name, value)
    if album is not None:
        photo.origin_album_id = album.id
        db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    db.commit()
    return Setup(photo, front, back)


def make_album(
    db: Session, start: date | None = None, end: date | None = None, **fields: Any
) -> Album:
    album = Album(name="Album", period_start=start, period_end=end, **fields)
    if start and not fields.get("period_text"):
        album.period_text = str(start.year)
    db.add(album)
    db.commit()
    return album


def back_result(
    text: str | None = None,
    date: str | None = "14.6.74",
    names: tuple[str, ...] = (),
    places: tuple[str, ...] = (),
) -> dict[str, Any]:
    """A back reading; unless given, the text is a line and the date as written."""
    text = text if text is not None else "\n".join(["Opa im Garten", *([date] if date else [])])
    return {"text": text, "date": date, "names": list(names), "places": list(places)}


def front_result(caption: str = "Zwei Kinder", stamp: str | None = None) -> dict[str, Any]:
    return {"caption": caption, "date_stamp_text": stamp}


def envelope_result(
    period: str | None = "Sommer 1974", places: tuple[str, ...] = (), notes: str | None = None
) -> dict[str, Any]:
    return {"text": "Urlaub", "period_text": period, "places": list(places), "notes": notes}


def add_reading(
    db: Session,
    side: PhotoSide,
    result: dict[str, Any] | None,
    *,
    slot: str = "reader_1",
    model: str | None = None,
    task: str | None = None,
    edit_version: int | None = None,
    error: str | None = None,
) -> Reading:
    reading = Reading(
        side_id=side.id,
        task=task or side.kind,
        reader_slot=slot,
        model=model or (MODEL if slot == "reader_1" else OTHER_MODEL),
        prompt_version="back-1",
        edit_version=side.edit_version if edit_version is None else edit_version,
        result=result,
        error=error,
    )
    db.add(reading)
    db.commit()
    return reading


def add_custom(
    db: Session, name: str, aliases: Sequence[str] = (), lat: float = 51.0, lon: float = 17.0
) -> CustomPlace:
    place = CustomPlace(name=name, aliases=list(aliases), latitude=lat, longitude=lon)
    db.add(place)
    db.commit()
    return place


def all_places(db: Session) -> list[CustomPlace]:
    return list(db.scalars(select(CustomPlace)))


def run(db: Session, photo: Photo, places_db: Path = NO_PLACES) -> None:
    suggest.suggest_photo(db, photo.id, places_db=places_db, today=TODAY)
    db.commit()
    db.expire_all()


def run_album(db: Session, album: Album, places_db: Path = NO_PLACES) -> None:
    suggest.suggest_album(db, album.id, places_db=places_db, today=TODAY)
    db.commit()
    db.expire_all()


def suggestions(
    db: Session, photo: Photo | Album, field: str | None = None, state: str | None = "open"
) -> list[Suggestion]:
    db.expire_all()
    column = Suggestion.photo_id if isinstance(photo, Photo) else Suggestion.album_id
    query = select(Suggestion).where(column == photo.id).order_by(Suggestion.field)
    if field:
        query = query.where(Suggestion.field == field)
    if state:
        query = query.where(Suggestion.state == state)
    return list(db.scalars(query))


def by_field(db: Session, photo: Photo | Album) -> dict[str, Suggestion]:
    return {s.field: s for s in suggestions(db, photo)}


def origin_of(db: Session, photo: Photo, field: str) -> FieldOrigin | None:
    db.expire_all()
    return db.get(FieldOrigin, (photo.id, field))


def day(text: str) -> datetime:
    return datetime.fromisoformat(f"{text}T12:00:00")


def set_year(photo: Photo, text: str = "1970") -> None:
    photo.date_value, photo.date_precision, photo.date_text = day(f"{text}-01-01"), "year", text
