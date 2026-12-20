"""Suggestions made from readings, and the auto-save of dates.

A reading is data from a photo. The jobs `suggest.photo` and `suggest.album` run after each stored
reading, on the main loop at AI priority, and are idempotent: they compute what the current
readings ask for and bring the open suggestions to that.

Rules:

- Only readings of the side's current kind (`reading.task == side.kind`, which differs after a
  swap) and edit version count, the latest good one of each reader.
- At most one open suggestion per photo and field (album and field). A different value replaces
  it (`replaced`); a value that was decided before (ignored, accepted, edited, undone, auto-saved)
  is never made again.
- A field is only suggested while it is empty or `auto` and the value differs from the current
  one. A value without an origin is not touched: nobody knows who wrote it. An album field is
  only suggested while it is empty.
- A date is saved unreviewed (`auto`) only under the conditions of `auto_saved`.
"""

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai.origin import ORIGIN_OF_SUGGESTION, is_empty, set_origin
from umseitig.ai.settings import auto_save_dates
from umseitig.config import get_settings
from umseitig.db import lock_rows, make_engine
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.library.dates import ParsedDate, Period, parse_date, period_of
from umseitig.library.history import field_value, side_of
from umseitig.library.photos import context_album, write_field
from umseitig.library.routes import album_period
from umseitig.models import Album, FieldOrigin, Photo, PhotoSide, Reading, Suggestion, now
from umseitig.places.lookup import is_clear, lookup
from umseitig.places.normalise import normalise

log = logging.getLogger(__name__)

# states that let the same value come back: a suggestion that is still open or was replaced
UNDECIDED = ("open", "replaced")
PHOTO_FIELDS = ("date", "back_text", "names", "place", "caption")
ALBUM_FIELDS = ("period", "place", "notes")
DATE_KEYS = ("value", "precision", "approximate", "text")
PLACE_KEYS = ("name", "latitude", "longitude")


def folded(text: str) -> str:
    return " ".join(text.casefold().split())


def squeezed(text: str) -> str:
    return " ".join(text.split())


def field_of(field: str, value: Any) -> Any:
    """What a suggestion's value writes into the field: its value without the extra keys."""
    if field == "date":
        return {key: value[key] for key in DATE_KEYS}
    if field == "place":
        return {key: value[key] for key in PLACE_KEYS}
    return value


@dataclass
class Wanted:
    """What the readings ask for in one field."""

    value: Any
    key: str
    readings: list[Reading]
    side: PhotoSide | None = None


def current_readings(db: Session, side: PhotoSide | None) -> list[Reading]:
    """The latest good reading of each reader for the side as it is now, reader_1 first."""
    if side is None or side.discarded_at is not None:
        return []
    rows = db.scalars(
        select(Reading)
        .where(
            Reading.side_id == side.id,
            Reading.task == side.kind,
            Reading.edit_version == side.edit_version,
            Reading.reader_slot.is_not(None),
            Reading.result.is_not(None),
        )
        .order_by(Reading.created_at, Reading.id)
    )
    latest = {str(r.reader_slot): r for r in rows if isinstance(r.result, dict)}
    return [latest[slot] for slot in sorted(latest)]


def _text(reading: Reading, key: str) -> str | None:
    value = reading.result.get(key) if isinstance(reading.result, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _strings(reading: Reading, key: str) -> list[str]:
    value = reading.result.get(key) if isinstance(reading.result, dict) else None
    items = value if isinstance(value, list) else []
    return [i.strip() for i in items if isinstance(i, str) and i.strip()]


def _pick(items: list[tuple[Reading, Any, str]], side: PhotoSide | None) -> Wanted | None:
    """The first reader's value, with every reading that came to the same value."""
    if not items:
        return None
    _, value, key = items[0]
    return Wanted(value, key, [r for r, _, k in items if k == key], side)


def _texts(readings: list[Reading], key: str, side: PhotoSide | None) -> Wanted | None:
    return _pick([(r, t, folded(t)) for r in readings if (t := _text(r, key))], side)


# --- dates -----------------------------------------------------------------------------------


@dataclass
class Dated:
    reading: Reading
    text: str
    parsed: ParsedDate
    # the text was read by the rules alone: the album period did not change the result
    plain: bool

    @property
    def key(self) -> str:
        assert self.parsed.value is not None  # noqa: S101
        return f"{self.parsed.value.isoformat()}|{self.parsed.precision}|{self.parsed.approximate}"

    @property
    def verbatim(self) -> bool:
        """Whether this reader's date text stands in its own back text, whitespace aside."""
        return squeezed(self.text) in squeezed(_text(self.reading, "text") or "")


def _dated(readings: list[Reading], key: str, today: date, period: Period | None) -> list[Dated]:
    found = []
    for reading in readings:
        if not (text := _text(reading, key)):
            continue
        parsed = parse_date(text, today=today, period=period)
        if parsed.error or parsed.value is None:
            continue
        bare = parse_date(text, today=today) if period else parsed
        same = (bare.value, bare.precision) == (parsed.value, parsed.precision)
        found.append(Dated(reading, text, parsed, bare.error is None and same))
    return found


def _date_wanted(dated: list[Dated], side: PhotoSide | None) -> Wanted | None:
    if not dated:
        return None
    first = dated[0]
    assert first.parsed.value is not None  # noqa: S101
    value = {
        "value": first.parsed.value.isoformat(),
        "precision": first.parsed.precision,
        "approximate": first.parsed.approximate,
        "text": first.text,
        "agreement": len(dated) > 1 and len({d.key for d in dated}) == 1,
    }
    return Wanted(value, first.key, [d.reading for d in dated], side)


def may_auto_save(photo: Photo, dated: list[Dated], context: Period | None) -> bool:
    """Whether the date may be saved without review.

    All of: two readers with different models read the same calculated date from the same back;
    the rules alone gave it (no album-period century switch, no error); it is not in the future
    and lies in the album period if there is one; nobody set the date yet; each reader's date text
    stands verbatim in its own back text. A date field with a value, auto or not, is never
    overwritten: a new date there is only suggested.
    """
    if (
        len(dated) < 2
        or len({d.reading.model for d in dated}) < 2
        or len({d.key for d in dated}) != 1
    ):
        return False
    if not all(d.plain and d.verbatim for d in dated):
        return False
    if context is not None:
        covered = period_of(dated[0].parsed)
        if covered.start < context.start or covered.end > context.end:
            return False
    return is_empty("date", field_value(photo, "date"))


# --- places ----------------------------------------------------------------------------------


def _place(texts: list[str], places_db: Path) -> tuple[Any, str] | None:
    """The first named place the database knows; else the first name as it is."""
    for text in texts:
        found = lookup(text, db_path=places_db, limit=5)
        if not found:
            continue
        top = found[0]
        if is_clear(found):
            value = {
                "name": top.name,
                "latitude": top.latitude,
                "longitude": top.longitude,
                "place_id": top.place_id,
                "text": text,
            }
            return value, f"id:{top.place_id}"
        value = {
            "name": text,
            "latitude": None,
            "longitude": None,
            "place_id": None,
            "text": text,
            "candidates": [asdict(c) for c in found],
        }
        return value, f"name:{normalise(text)}"
    if texts:
        value = {"name": texts[0], "latitude": None, "longitude": None, "place_id": None}
        return value | {"text": texts[0]}, f"name:{normalise(texts[0])}"
    return None


def _places(readings: list[Reading], places_db: Path, side: PhotoSide | None) -> Wanted | None:
    items = []
    for reading in readings:
        if found := _place(_strings(reading, "places"), places_db):
            items.append((reading, *found))
    return _pick(items, side)


# --- bringing the suggestions up to date -----------------------------------------------------


def _sync(
    db: Session, target: Photo | Album, field: str, want: Wanted | None, side: PhotoSide | None
) -> Suggestion | None:
    """Makes the open suggestion of the field the wanted one, or none. Returns what is open."""
    column = Suggestion.photo_id if isinstance(target, Photo) else Suggestion.album_id
    ours = (column == target.id, Suggestion.field == field)
    decided = want is not None and (
        db.scalar(
            select(Suggestion.id)
            .where(*ours, Suggestion.state.not_in(UNDECIDED), Suggestion.value_key == want.key)
            .limit(1)
        )
        is not None
    )
    wanted = None if decided else want
    kept = None
    for old in db.scalars(
        select(Suggestion).where(*ours, Suggestion.state == "open").order_by(Suggestion.created_at)
    ):
        if wanted is not None and kept is None and old.value_key == wanted.key:
            kept = old
            old.value = wanted.value
            old.reading_ids = [str(r.id) for r in wanted.readings]
            old.side_id = side.id if side else None
        else:
            old.state = "replaced"
    if wanted is None or kept is not None:
        return kept
    new = Suggestion(
        photo_id=target.id if isinstance(target, Photo) else None,
        album_id=target.id if isinstance(target, Album) else None,
        side_id=side.id if side else None,
        field=field,
        value=wanted.value,
        value_key=wanted.key,
        origin="model",
        reading_ids=[str(r.id) for r in wanted.readings],
    )
    db.add(new)
    db.flush()
    return new


def _replaceable(db: Session, photo: Photo, field: str, want: Wanted) -> bool:
    origin_field = ORIGIN_OF_SUGGESTION[field]
    current = field_value(photo, origin_field)
    if is_empty(origin_field, current):
        return True
    origin = db.scalar(
        select(FieldOrigin.origin).where(
            FieldOrigin.photo_id == photo.id, FieldOrigin.field == origin_field
        )
    )
    return origin == "auto" and not _same(photo, field, want)


def _same(photo: Photo, field: str, want: Wanted) -> bool:
    if field == "date":
        got = photo.date_value
        return got is not None and want.key == (
            f"{got.isoformat()}|{photo.date_precision}|{photo.date_approximate}"
        )
    if field == "place":
        return normalise(photo.place_name or "") == normalise(want.value["name"])
    return folded(getattr(photo, ORIGIN_OF_SUGGESTION[field]) or "") == want.key


def suggest_photo(db: Session, photo_id: UUID, *, places_db: Path, today: date) -> None:
    """Brings the open suggestions of a photo up to date with its current readings."""
    found = lock_rows(db, Photo, [photo_id])
    photo: Photo | None = found[0] if found else None
    if photo is None or photo.deleted_at is not None or not photo.visible:
        return
    back, front = side_of(photo, "back"), side_of(photo, "front")
    backs, fronts = current_readings(db, back), current_readings(db, front)
    album = context_album(db, photo)
    period = album_period(album) if album else None
    dated = _dated(backs, "date", today, period)
    date_side = back
    if not dated:  # a written date wins over a printed stamp
        dated, date_side = _dated(fronts, "date_stamp_text", today, period), front
    names = _pick(
        [(r, ", ".join(n), folded(", ".join(n))) for r in backs if (n := _strings(r, "names"))],
        back,
    )
    wanted = {
        "date": _date_wanted(dated, date_side),
        "back_text": _texts(backs, "text", back),
        "names": names,
        "place": _places(backs, places_db, back),
        "caption": _texts(fronts, "caption", front),
    }
    for field in PHOTO_FIELDS:
        want = wanted[field]
        if want is not None and not _replaceable(db, photo, field, want):
            want = None
        suggestion = _sync(db, photo, field, want, want.side if want else None)
        if (
            field == "date"
            and suggestion is not None
            and suggestion.state == "open"
            and date_side is back
            and auto_save_dates(db)
            and may_auto_save(photo, dated, period)
        ):
            _save(db, photo, suggestion)


def _save(db: Session, photo: Photo, suggestion: Suggestion) -> None:
    write_field(db, photo, "date", field_of("date", suggestion.value), None, None)
    set_origin(db, photo.id, "date", "auto", None, suggestion.id)
    suggestion.state = "auto_saved"
    suggestion.decided_at = now()
    photo.version += 1


def _period_wanted(readings: list[Reading], today: date, side: PhotoSide | None) -> Wanted | None:
    items = []
    for reading in readings:
        if not (text := _text(reading, "period_text")):
            continue
        parsed = parse_date(text, today=today)
        if parsed.error or parsed.value is None:
            continue
        covered = period_of(parsed)
        key = f"{covered.start.isoformat()}|{covered.end.isoformat()}"
        value = {"text": text, "start": covered.start.isoformat(), "end": covered.end.isoformat()}
        items.append((reading, value, key))
    return _pick(items, side)


def suggest_album(db: Session, album_id: UUID, *, places_db: Path, today: date) -> None:
    """Brings the open suggestions of an album up to date with the reading of its envelope."""
    album = db.get(Album, album_id)
    if album is None:
        return
    side = db.get(PhotoSide, album.envelope_side_id) if album.envelope_side_id else None
    readings = current_readings(db, side)
    wanted = {
        "period": _period_wanted(readings, today, side),
        "place": _places(readings, places_db, side),
        "notes": _texts(readings, "notes", side),
    }
    empty = {
        "period": album.period_start is None and not album.period_text,
        "place": not album.place_name and album.latitude is None,
        "notes": not album.notes,
    }
    for field in ALBUM_FIELDS:
        want = wanted[field] if empty[field] else None
        _sync(db, album, field, want, side)


# --- the jobs --------------------------------------------------------------------------------


def queue_suggestions(db: Session, reading: Reading) -> None:
    """After a reading is stored: queues the suggestions of its photo, or of its envelope's album.

    Each reading queues a job of its own: a job that is running has maybe read the readings
    already, so a shared key could lose the new one.
    """
    if reading.result is None:
        return
    side = db.get(PhotoSide, reading.side_id)
    if side is None:
        return
    if side.kind == "envelope":
        target = db.scalar(select(Album.id).where(Album.envelope_side_id == side.id))
        job, key = "suggest.album", "album_id"
    else:
        target, job, key = side.photo_id, "suggest.photo", "photo_id"
    if target is not None:
        enqueue(
            db, job, {key: str(target)}, priority=Priority.AI, dedupe_key=f"suggest:{reading.id}"
        )


def _run(payload: dict[str, Any], key: str, make: Callable[..., None]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    today = datetime.now(UTC).date()
    try:
        with Session(engine) as db, db.begin():
            make(db, UUID(payload[key]), places_db=settings.places_db, today=today)
    finally:
        engine.dispose()


@register("suggest.photo")
def photo_job(payload: dict[str, Any]) -> None:
    _run(payload, "photo_id", suggest_photo)


@register("suggest.album")
def album_job(payload: dict[str, Any]) -> None:
    _run(payload, "album_id", suggest_album)
