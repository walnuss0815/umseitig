"""Suggestions made from readings, and the auto-save of dates.

A reading is data from a photo. The jobs `suggest.photo` and `suggest.album` run after each stored
reading, on the main loop at AI priority, and are idempotent: they compute what the current
readings ask for and bring the open suggestions to that.

Rules:

- Only readings of the side's current kind (`reading.task == side.kind`, which differs after a
  swap) and edit version count, the latest good one of each reader.
- At most one open suggestion per photo and field (album and field). A different value replaces
  it (`replaced`); a value that was decided before (ignored, accepted, edited, undone, auto-saved)
  is never made again, the next value of another reader comes instead.
- A photo field gets a suggestion whenever the value differs from the current one,
  also when a person set it: such a suggestion is flagged `over_confirmed` in the API, is never
  taken by accept-all, and changes nothing until a person accepts it. An album field is only
  suggested while it is empty (an album place also while it has a name but no coordinates).
- A place match only adds coordinates: the read or saved name stays. A saved name without
  coordinates is completed by the exact place lookup (origin `lookup`), never replaced.
- A photo with no date yet gets the album's period as a suggestion (`album_period`), after the
  dates read from it: when those were decided, or none was read.
- A date is saved unreviewed (`auto`) only under the conditions of `may_auto_save`.
"""

import logging
import re
from collections.abc import Callable, Iterable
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
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    CustomPlace,
    Photo,
    PhotoSide,
    Reading,
    Suggestion,
    now,
)
from umseitig.places.lookup import Candidate, clear, exact, rank_custom
from umseitig.places.normalise import normalise, place_key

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
    origin: str = "model"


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


def _pick(items: list[tuple[Reading, Any, str]], side: PhotoSide | None) -> list[Wanted]:
    """One wish per different value, the first reader's first, each with the readings that came
    to that value."""
    wishes: dict[str, Wanted] = {}
    for reading, value, key in items:
        wish = wishes.setdefault(key, Wanted(value, key, [], side))
        wish.readings.append(reading)
    return list(wishes.values())


def _texts(readings: list[Reading], key: str, side: PhotoSide | None) -> list[Wanted]:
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
        """Whether this reader's date text stands in its own back text as it is, whitespace aside
        and not as part of a longer number or word."""
        text = re.escape(squeezed(self.text))
        back = squeezed(_text(self.reading, "text") or "")
        return re.search(rf"(?<!\w){text}(?!\w)", back) is not None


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


def _date_wanted(dated: list[Dated], side: PhotoSide | None) -> list[Wanted]:
    agreement = len(dated) > 1 and len({d.key for d in dated}) == 1
    wishes: dict[str, Wanted] = {}
    for d in dated:
        assert d.parsed.value is not None  # noqa: S101
        value = {
            "value": d.parsed.value.isoformat(),
            "precision": d.parsed.precision,
            "approximate": d.parsed.approximate,
            "text": d.text,
            "agreement": agreement,
        }
        wishes.setdefault(d.key, Wanted(value, d.key, [], side)).readings.append(d.reading)
    return list(wishes.values())


def period_wishes(album: Album, today: date) -> list[Wanted]:
    """The album's period as the date of a photo: its precision, approximate."""
    parsed = parse_date(album.period_text or "", today=today)
    if parsed.value is None:
        return []
    value = {
        "value": parsed.value.isoformat(),
        "precision": parsed.precision,
        "approximate": True,
        "text": album.period_text,
        "agreement": False,
    }
    key = f"period:{parsed.value.isoformat()}|{parsed.precision}"
    return [Wanted(value, key, [], None, "album_period")]


def _periods(db: Session, photo: Photo, context: Album | None) -> list[Period]:
    """The periods of all albums the photo is in, set ones only."""
    albums = {
        a.id: a
        for a in db.scalars(
            select(Album)
            .join(AlbumPhoto, AlbumPhoto.album_id == Album.id)
            .where(AlbumPhoto.photo_id == photo.id)
        )
    }
    if context is not None:
        albums[context.id] = context
    return [p for a in albums.values() if (p := album_period(a)) is not None]


def _person_dated(db: Session, photo: Photo) -> bool:
    """Whether a person ever wrote the date, also one who cleared it again."""
    return (
        db.scalar(
            select(ChangeLog.id)
            .where(
                ChangeLog.photo_id == photo.id,
                ChangeLog.field == "date",
                ChangeLog.changed_by.is_not(None),
            )
            .limit(1)
        )
        is not None
    )


def may_auto_save(db: Session, photo: Photo, dated: list[Dated], periods: list[Period]) -> bool:
    """Whether the date may be saved without review.

    All of: two readers with different models read the same calculated date from the same back;
    the rules alone gave it (no album-period century switch, no error); it is not in the future
    and lies inside the period of every album of the photo that has one; no person set or cleared
    the date before (the change log has no row of a person for it) and it is empty; each reader's
    date text stands verbatim in its own back text. A date field with a value, auto or not, is
    never overwritten: a new date there is only suggested.
    """
    if (
        len(dated) < 2
        or len({d.reading.model for d in dated}) < 2
        or len({d.key for d in dated}) != 1
    ):
        return False
    if not all(d.plain and d.verbatim for d in dated):
        return False
    covered = period_of(dated[0].parsed)
    if any(covered.start < p.start or covered.end > p.end for p in periods):
        return False
    return is_empty("date", field_value(photo, "date")) and not _person_dated(db, photo)


# --- places ----------------------------------------------------------------------------------


def place_value(text: str, found: list[Candidate]) -> tuple[dict[str, Any], str]:
    """The value and key of one place text. A match only adds coordinates: the text stays the
    name."""
    key = f"name:{normalise(text)}"
    if not found:
        return {
            "name": text,
            "latitude": None,
            "longitude": None,
            "place_id": None,
            "text": text,
        }, key
    top = found[0]
    if clear(found):
        value = {
            "name": text,
            "latitude": top.latitude,
            "longitude": top.longitude,
            "place_id": top.place_id,
            "source": top.source,
            "text": text,
        }
        if top.source == "custom":
            return value | {"custom_name": top.name}, f"custom:{top.place_id}"
        return value, f"id:{top.place_id}"
    value = {"name": text, "latitude": None, "longitude": None, "place_id": None, "text": text}
    return value | {"candidates": [asdict(c) for c in found]}, key


def _place(db: Session, texts: list[str], places_db: Path) -> tuple[Any, str] | None:
    """The first named place the databases know; else the first name as it is."""
    for text in texts:
        if found := exact(text, db, places_db=places_db):
            return place_value(text, found)
    return place_value(texts[0], []) if texts else None


def _places(
    db: Session, readings: list[Reading], places_db: Path, side: PhotoSide | None
) -> list[Wanted]:
    items = []
    for reading in readings:
        if found := _place(db, _strings(reading, "places"), places_db):
            items.append((reading, *found))
    return _pick(items, side)


def synonym_wish(db: Session, target: Photo | Album) -> Wanted | None:
    """The custom place the model took the saved name to mean, as a suggestion that only adds
    its coordinates; none when there is no answer or its id is not a custom place."""
    reading = db.scalar(
        select(Reading)
        .where(
            Reading.task == "place_synonym",
            Reading.input == place_key(target.place_name or ""),
            Reading.result.is_not(None),
        )
        .order_by(Reading.created_at.desc(), Reading.id.desc())
        .limit(1)
    )
    if reading is None or not isinstance(reading.result, dict) or not target.place_name:
        return None
    try:  # any existing custom place is accepted, not only the ones sent; a person still accepts it
        place = db.get(CustomPlace, UUID(str(reading.result.get("place_id"))))
    except ValueError:
        return None
    if place is None:
        return None
    # the candidate is built from the place itself: its own name matches exactly
    found = rank_custom(place.name, [place], exact_only=True)
    value, key = place_value(target.place_name, found)
    # own key space with the name: a decision on a reader's suggestion of this place or on
    # another name of the same place must not block it
    return Wanted(value, f"synonym:{place_key(target.place_name)}:{key}", [reading], None, "model")


def place_wishes(
    db: Session,
    target: Photo | Album,
    readings: list[Reading],
    places_db: Path,
    side: PhotoSide | None,
) -> list[Wanted]:
    """A saved name without coordinates is completed by the exact lookup, never replaced; else
    the readers' places."""
    if target.place_name and target.latitude is None:
        found = exact(target.place_name, db, places_db=places_db)
        if not found:
            wish = synonym_wish(db, target)
            return [wish] if wish else []
        value, key = place_value(target.place_name, found)
        # own key space: a decided reader suggestion of the same place must not block it
        return [Wanted(value, f"lookup:{key}", [], side, "lookup")]
    return _places(db, readings, places_db, side)


# --- bringing the suggestions up to date -----------------------------------------------------


def sync(db: Session, target: Photo | Album, field: str, wishes: list[Wanted]) -> Suggestion | None:
    """Makes the open suggestion of the field the first wish whose value was not decided before,
    or none. Returns what is open."""
    column = Suggestion.photo_id if isinstance(target, Photo) else Suggestion.album_id
    ours = (column == target.id, Suggestion.field == field)
    decided = set(
        db.scalars(select(Suggestion.value_key).where(*ours, Suggestion.state.not_in(UNDECIDED)))
    )
    wanted = next((w for w in wishes if w.key not in decided), None)
    kept = None
    for old in db.scalars(
        select(Suggestion)
        .where(*ours, Suggestion.state == "open")
        .order_by(Suggestion.created_at)
        .with_for_update()
    ):
        if wanted is not None and kept is None and old.value_key == wanted.key:
            kept = old
            old.value = wanted.value
            old.origin = wanted.origin
            old.reading_ids = [str(r.id) for r in wanted.readings]
            old.side_id = wanted.side.id if wanted.side else None
        else:
            old.state = "replaced"
    if wanted is None or kept is not None:
        return kept
    new = Suggestion(
        photo_id=target.id if isinstance(target, Photo) else None,
        album_id=target.id if isinstance(target, Album) else None,
        side_id=wanted.side.id if wanted.side else None,
        field=field,
        value=wanted.value,
        value_key=wanted.key,
        origin=wanted.origin,
        reading_ids=[str(r.id) for r in wanted.readings],
    )
    db.add(new)
    db.flush()
    return new


def _differs(photo: Photo, field: str, want: Wanted) -> bool:
    """Whether the wish says something new: the field is empty or holds another value."""
    name = ORIGIN_OF_SUGGESTION[field]
    return is_empty(name, field_value(photo, name)) or not _same(photo, field, want)


def _same(photo: Photo, field: str, want: Wanted) -> bool:
    if field == "date":
        got = photo.date_value
        return got is not None and want.key == (
            f"{got.isoformat()}|{photo.date_precision}|{photo.date_approximate}"
        )
    if field == "place":
        if place_key(photo.place_name or "") != place_key(want.value["name"]):
            return False
        if photo.latitude is not None:  # the saved place is kept: its coordinates are not replaced
            return True
        # no coordinates yet: a name alone or a lookup's candidates add nothing new, else they do
        return want.value["latitude"] is None and not want.value.get("candidates")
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
    dates = _date_wanted(dated, date_side)
    if album is not None and period is not None and is_empty("date", field_value(photo, "date")):
        dates += period_wishes(album, today)  # last: it comes when the read dates were decided
    names = _pick(
        [(r, ", ".join(n), folded(", ".join(n))) for r in backs if (n := _strings(r, "names"))],
        back,
    )
    wanted = {
        "date": dates,
        "back_text": _texts(backs, "text", back),
        "names": names,
        "place": place_wishes(db, photo, backs, places_db, back),
        "caption": _texts(fronts, "caption", front),
    }
    for field in PHOTO_FIELDS:
        wishes = [w for w in wanted[field] if _differs(photo, field, w)]
        suggestion = sync(db, photo, field, wishes)
        if (
            field == "date"
            and suggestion is not None
            and suggestion.state == "open"
            and suggestion.origin == "model"
            and date_side is back
            and auto_save_dates(db)
            and may_auto_save(db, photo, dated, _periods(db, photo, album))
        ):
            _save(db, photo, suggestion)


def _save(db: Session, photo: Photo, suggestion: Suggestion) -> None:
    write_field(db, photo, "date", field_of("date", suggestion.value), None, None, origin="auto")
    set_origin(db, photo.id, "date", "auto", None, suggestion.id)
    suggestion.state = "auto_saved"
    suggestion.decided_at = now()
    photo.version += 1


def _album_period_wanted(
    readings: list[Reading], today: date, side: PhotoSide | None
) -> list[Wanted]:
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
    found = lock_rows(db, Album, [album_id])  # the album first, then its photos
    album: Album | None = found[0] if found else None
    if album is None:
        return
    side = db.get(PhotoSide, album.envelope_side_id) if album.envelope_side_id else None
    readings = current_readings(db, side)
    wanted = {
        "period": _album_period_wanted(readings, today, side),
        "place": place_wishes(db, album, readings, places_db, side),
        "notes": _texts(readings, "notes", side),
    }
    empty = {
        "period": album.period_start is None and not album.period_text,
        "place": album.latitude is None,  # no name: the readers' place; a name: its completion
        "notes": not album.notes,
    }
    for field in ALBUM_FIELDS:
        sync(db, album, field, wanted[field] if empty[field] else [])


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


def queue_period(db: Session, album: Album) -> None:
    """After an album's period changed: queues the suggestions of its shown photos, which may be
    given the period as their date. One job per photo and album version."""
    members = select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album.id)
    shown = select(Photo.id).where(
        Photo.id.in_(members), Photo.visible.is_(True), Photo.deleted_at.is_(None)
    )
    queue_photos(db, album, list(db.scalars(shown)))


def queue_photos(db: Session, album: Album, photo_ids: Iterable[UUID]) -> None:
    """Queues the suggestions of photos whose album context changed: they join or leave the album
    or its period changed. One job per photo and album version while it waits."""
    for photo_id in photo_ids:
        enqueue(
            db,
            "suggest.photo",
            {"photo_id": str(photo_id)},
            priority=Priority.AI,
            dedupe_key=f"suggest:period:{photo_id}:{album.version}",
        )


def queue_after_merge(db: Session, photo: Photo) -> None:
    """After a merge or its undo changed what the photo has: queues its suggestions again."""
    enqueue(
        db,
        "suggest.photo",
        {"photo_id": str(photo.id)},
        priority=Priority.AI,
        dedupe_key=f"suggest:merge:{photo.id}:{photo.version}",
    )


def drop_period(db: Session, album: Album, photo_ids: Iterable[UUID]) -> None:
    """Photos left the album: their open date suggestions made from its period go (`replaced`)."""
    for s in db.scalars(
        select(Suggestion).where(
            Suggestion.photo_id.in_(list(photo_ids)),
            Suggestion.field == "date",
            Suggestion.origin == "album_period",
            Suggestion.state == "open",
        )
    ):
        if s.value.get("text") == album.period_text:
            s.state = "replaced"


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
