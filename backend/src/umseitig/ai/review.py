"""What people do with suggestions: accept (also edited), ignore, accept all, the album period,
and undo of auto-saved dates.

A photo suggestion is applied under the photo's lock with the photo's `version`, an album one under
the album's lock with the album's. A value a person accepts untouched has the origin `accepted`, an
edited one `manual`; either way nothing but a person changes it afterwards.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.orm import Session

from umseitig.ai.origin import clear_origin, is_empty, origin_field, over_confirmed, set_origin
from umseitig.ai.suggest import field_of, period_wishes, queue_period, sync
from umseitig.db import lock_rows
from umseitig.library.albums import album_detail, lock_album, set_period
from umseitig.library.dates import parse_date
from umseitig.library.history import field_value
from umseitig.library.photos import (
    date_field,
    lock_photos,
    photo_out,
    refuse,
    usable,
    write_field,
)
from umseitig.library.schemas import PhotoOut, PlaceIn
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    FieldOrigin,
    Photo,
    PhotoSide,
    Reading,
    Suggestion,
    User,
    now,
)
from umseitig.places.backfill import queue_completion
from umseitig.places.normalise import place_key
from umseitig.storage.previews import rerender

ROTATIONS = (0, 90, 180, 270)


class SourceOut(BaseModel):
    reading_id: uuid.UUID
    reader_slot: str | None
    model: str


class SuggestionOut(BaseModel):
    id: uuid.UUID
    photo_id: uuid.UUID | None
    album_id: uuid.UUID | None
    side_id: uuid.UUID | None
    field: str
    # text from a photo: show it escaped, never as markup
    value: Any
    origin: str
    state: str
    sources: list[SourceOut]
    candidates: list[dict[str, Any]] | None
    # an open suggestion for a field a person set (or nobody vouches for): accept-all and the
    # period apply leave it alone, only a single accept overwrites it
    over_confirmed: bool
    # whether Accept all takes it: false for what needs a person's own accept (over a confirmed
    # value, an AI place match, a "Which place?" choice) and for anything not open
    in_accept_all: bool
    # a saved name the AI took to mean a custom place of yours: the source shows "AI"
    ai_match: bool
    # the version of the photo (or album) to send when accepting
    target_version: int
    created_at: datetime
    decided_at: datetime | None


def outputs(db: Session, items: list[Suggestion]) -> list[SuggestionOut]:
    wanted = {uuid.UUID(i) for s in items for i in s.reading_ids}
    readings = {r.id: r for r in db.scalars(select(Reading).where(Reading.id.in_(wanted)))}
    photos = {
        p.id: p
        for p in db.scalars(
            select(Photo).where(Photo.id.in_({s.photo_id for s in items if s.photo_id}))
        )
    }
    origins = {
        (o.photo_id, o.field): o.origin
        for o in db.scalars(select(FieldOrigin).where(FieldOrigin.photo_id.in_(list(photos))))
    }
    sides = {
        x.id: x.kind
        for x in db.scalars(
            select(PhotoSide).where(
                PhotoSide.id.in_({s.side_id for s in items if s.field == "rotation" and s.side_id})
            )
        )
    }
    albums = {
        a.id: a.version
        for a in db.scalars(
            select(Album).where(Album.id.in_({s.album_id for s in items if s.album_id}))
        )
    }
    out = []
    for s in items:
        sources = [
            SourceOut(reading_id=r.id, reader_slot=r.reader_slot, model=r.model)
            for i in s.reading_ids
            if (r := readings.get(uuid.UUID(i))) is not None
        ]
        candidates = s.value.get("candidates") if isinstance(s.value, dict) else None
        target = photos[s.photo_id].version if s.photo_id else albums[s.album_id]  # type: ignore[index]
        over = False
        if s.photo_id and s.state == "open":
            kind = sides.get(s.side_id) if s.field == "rotation" and s.side_id else None
            field = None if s.field == "rotation" and kind is None else origin_field(s.field, kind)
            if field:
                photo = photos[s.photo_id]
                over = over_confirmed(photo, field, origins.get((s.photo_id, field))) and not (
                    adds_coordinates_only(photo, s)
                )
        out.append(
            SuggestionOut(
                id=s.id,
                photo_id=s.photo_id,
                album_id=s.album_id,
                side_id=s.side_id,
                field=s.field,
                value=s.value,
                origin=s.origin,
                state=s.state,
                sources=sources,
                candidates=candidates,
                over_confirmed=over,
                in_accept_all=s.state == "open" and not over and not asks_a_person(s),
                ai_match=is_ai_match(s),
                target_version=target,
                created_at=s.created_at,
                decided_at=s.decided_at,
            )
        )
    return out


def list_suggestions(
    db: Session, *, album_id: uuid.UUID | None, photo_id: uuid.UUID | None, state: str, limit: int
) -> list[SuggestionOut]:
    query = (
        select(Suggestion)
        .outerjoin(Photo, Photo.id == Suggestion.photo_id)
        .where(
            Suggestion.state == state,
            or_(
                Suggestion.album_id.is_not(None),
                and_(Photo.visible.is_(True), Photo.deleted_at.is_(None)),
            ),
        )
        # the album's own come first, so a cut at `limit` never drops them
        .order_by(Suggestion.album_id.is_(None), Suggestion.created_at, Suggestion.id)
        .limit(limit)
    )
    if photo_id:
        query = query.where(Suggestion.photo_id == photo_id)
    if album_id:
        members = select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album_id)
        query = query.where(or_(Suggestion.album_id == album_id, Suggestion.photo_id.in_(members)))
    return outputs(db, list(db.scalars(query)))


def open_count(db: Session) -> int:
    """Photos the review without an album lists: the same condition as `open_suggestions`."""
    return (
        db.scalar(
            select(func.count())
            .select_from(Photo)
            .where(
                Photo.visible.is_(True),
                Photo.deleted_at.is_(None),
                exists().where(Suggestion.photo_id == Photo.id, Suggestion.state == "open"),
            )
        )
        or 0
    )


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise refuse(422, "empty_value")
    return value.strip()


def adds_coordinates_only(photo: Photo, s: Suggestion) -> bool:
    """Whether the suggestion only adds coordinates to the photo's own place name: not an
    overwrite, so accept-all takes it. Coordinates typed since are never replaced."""
    return (
        s.field == "place"
        and s.origin == "lookup"
        and s.value["latitude"] is not None
        and photo.latitude is None
        and place_key(s.value["name"]) == place_key(photo.place_name or "")
    )


def is_ai_match(s: Suggestion) -> bool:
    return s.field == "place" and s.value_key.startswith("synonym:")


def asks_a_person(s: Suggestion) -> bool:
    """A place only a person's own accept may take: what the AI took a saved name to mean, or any
    place with candidates, whoever found them, which answers "Which place?"."""
    return s.field == "place" and (is_ai_match(s) or bool((s.value or {}).get("candidates")))


def _place(s: Suggestion, value: Any) -> tuple[dict[str, Any], bool, int | None]:
    """The place to write, whether a person edited it, and its GeoNames id if it has one."""
    if value is None:
        geonames = s.value.get("source", "geonames") == "geonames"
        return field_of("place", s.value), False, s.value.get("place_id") if geonames else None
    if isinstance(value, dict) and "place_id" in value and set(value) <= {"place_id", "source"}:
        # a choice among what the databases offered, or the one place found; the name stays
        known = s.value.get("candidates") or [s.value]
        source = value.get("source", "geonames")
        for candidate in known:
            if (
                candidate.get("source", "geonames") == source
                and candidate.get("place_id") == value["place_id"]
                and value["place_id"] is not None
            ):
                new = {
                    "name": s.value["name"],
                    "latitude": candidate["latitude"],
                    "longitude": candidate["longitude"],
                }
                return new, False, candidate["place_id"] if source == "geonames" else None
        raise refuse(422, "not_a_candidate")
    try:
        new = PlaceIn.model_validate(value).value()
    except ValidationError:
        raise refuse(422, "invalid_place") from None
    if new["name"] is None and new["latitude"] is None:
        raise refuse(422, "empty_value")
    return new, new != field_of("place", s.value), None


def _photo_value(db: Session, photo: Photo, s: Suggestion, value: Any) -> tuple[Any, bool]:
    """The value to write into the photo and whether it differs from the suggested one."""
    match s.field:
        case "date":
            if value is None:
                return field_of("date", s.value), False
            new = date_field(db, photo, _text(value))
            return new, new != field_of("date", s.value)
        case "place":
            new, edited, _ = _place(s, value)
            return new, edited
        case "rotation":
            if value is None:
                return s.value["rotation"], False
            if isinstance(value, bool) or value not in ROTATIONS:
                raise refuse(422, "invalid_rotation")
            return value, value != s.value["rotation"]
        case _:
            if value is None:
                return s.value, False
            return _text(value), _text(value) != s.value


def _decide(s: Suggestion, user: User, *, edited: bool) -> None:
    s.state = "edited" if edited else "accepted"
    s.decided_by, s.decided_at = user.id, now()


def rotation_side(db: Session, photo: Photo, s: Suggestion) -> PhotoSide | None:
    """The side a rotation suggestion is for, or None if it is no side of the photo any more:
    swapped away, discarded or removed since."""
    side = db.get(PhotoSide, s.side_id) if s.side_id else None
    if (
        side is None
        or side.photo_id != photo.id
        or side.kind not in ("front", "back")
        or side.discarded_at is not None
    ):
        return None
    return side


def overwrites(db: Session, photo: Photo, s: Suggestion) -> bool:
    """Whether the open suggestion would replace a value that is not the analysis's own."""
    if asks_a_person(s):
        return True  # always waits for a person
    if adds_coordinates_only(photo, s):
        return False
    side = rotation_side(db, photo, s) if s.field == "rotation" else None
    field = origin_field(s.field, side.kind if side else None)
    if field is None or (s.field == "rotation" and side is None):
        return False
    origin = db.scalar(
        select(FieldOrigin.origin).where(
            FieldOrigin.photo_id == photo.id, FieldOrigin.field == field
        )
    )
    return over_confirmed(photo, field, origin)


def apply_to_photo(
    db: Session,
    user: User,
    photo: Photo,
    s: Suggestion,
    value: Any = None,
    batch: uuid.UUID | None = None,
) -> bool:
    """Writes the suggestion into the locked photo. Returns whether a field changed."""
    side = rotation_side(db, photo, s) if s.field == "rotation" else None
    if s.field == "rotation" and side is None:
        raise refuse(409, "not_open")
    field = origin_field(s.field, side.kind if side else None)
    assert field is not None  # noqa: S101
    new, edited = _photo_value(db, photo, s, value)
    changed = write_field(db, photo, field, new, user.id, batch)
    if not is_empty(field, field_value(photo, field)):
        set_origin(db, photo.id, field, "manual" if edited else "accepted", user.id, s.id)
    if side is not None and changed:
        rerender(db, side)
    _decide(s, user, edited=edited)
    return changed


def _locked_suggestion(db: Session, suggestion_id: uuid.UUID) -> Suggestion:
    s = db.get(Suggestion, suggestion_id)
    if s is None:
        raise refuse(404, "not_found")
    return s


def _open_photo(db: Session, photo_id: uuid.UUID, version: int) -> Photo:
    photo = lock_photos(db, [photo_id]).get(photo_id)
    if photo is None or not usable(photo):
        raise refuse(404, "not_found")
    if photo.version != version:
        raise refuse(409, "version_conflict", current=photo_out(db, photo).model_dump(mode="json"))
    return photo


def _album_place(db: Session, album: Album, s: Suggestion, value: Any) -> bool:
    new, edited, place_id = _place(s, value)
    album.place_name, album.latitude, album.longitude = (
        new["name"],
        new["latitude"],
        new["longitude"],
    )
    album.place_id = place_id
    queue_completion(db, album)
    return edited


def apply_to_album(db: Session, album: Album, s: Suggestion, value: Any) -> bool:
    """Writes the suggestion into the locked album. Returns whether a person edited the value."""
    edited: bool
    album.version += 1  # first: the completion of a place is keyed by the new version
    match s.field:
        case "period":
            text = s.value["text"] if value is None else _text(value)
            set_period(album, text)
            edited = text != s.value["text"]
        case "place":
            edited = _album_place(db, album, s, value)
        case _:
            text = s.value if value is None else _text(value)
            album.notes = text
            edited = text != s.value
    return edited


def accept(
    db: Session, user: User, suggestion_id: uuid.UUID, version: int, value: Any
) -> SuggestionOut:
    s = _locked_suggestion(db, suggestion_id)
    if s.photo_id is not None:
        photo = _open_photo(db, s.photo_id, version)
        db.refresh(s, with_for_update=True)
        if s.state != "open":
            raise refuse(409, "not_open")
        if apply_to_photo(db, user, photo, s, value):
            photo.version += 1
    else:
        assert s.album_id is not None  # noqa: S101
        album = lock_album(db, s.album_id)
        if album.version != version:
            raise refuse(
                409, "version_conflict", current=album_detail(db, album).model_dump(mode="json")
            )
        db.refresh(s, with_for_update=True)
        if s.state != "open":
            raise refuse(409, "not_open")
        _decide(s, user, edited=apply_to_album(db, album, s, value))
        if s.field == "period":
            queue_period(db, album)  # its photos may be dated by the new period
    db.flush()
    return outputs(db, [s])[0]


def ignore(db: Session, user: User, suggestion_id: uuid.UUID) -> SuggestionOut:
    s = _locked_suggestion(db, suggestion_id)
    db.refresh(s, with_for_update=True)
    if s.state != "open":
        raise refuse(409, "not_open")
    s.state, s.decided_by, s.decided_at = "ignored", user.id, now()
    db.flush()
    return outputs(db, [s])[0]


def accept_all(db: Session, user: User, photo_id: uuid.UUID, version: int) -> PhotoOut:
    photo = _open_photo(db, photo_id, version)
    changed = False
    open_ = db.scalars(
        select(Suggestion)
        .where(Suggestion.photo_id == photo_id, Suggestion.state == "open")
        .order_by(Suggestion.created_at, Suggestion.id)
        .with_for_update()
    )
    for s in list(open_):
        if s.field == "rotation" and rotation_side(db, photo, s) is None:
            s.state = "replaced"  # its side is gone
        elif not overwrites(db, photo, s):  # those wait for a person to accept them one by one
            changed |= apply_to_photo(db, user, photo, s)
    if changed:
        photo.version += 1
    return photo_out(db, photo)


def apply_period(db: Session, user: User, album_id: uuid.UUID, version: int) -> dict[str, Any]:
    """Accepts the album-period date suggestions of the undated photos of the album in one batch.

    A photo gets its suggestion made here if it has none yet. One with another open date
    suggestion (a reading gave a date) or an ignored period is left to a person, and so is one
    with a date text (`13.5.`).
    """
    album = lock_album(db, album_id)
    if album.version != version:
        raise refuse(
            409, "version_conflict", current=album_detail(db, album).model_dump(mode="json")
        )
    if not album.period_text:
        raise refuse(422, "no_period")
    today = datetime.now(UTC).date()
    wishes = period_wishes(album, today)
    if not wishes:
        raise refuse(422, parse_date(album.period_text, today=today).error or "unrecognised")
    members = db.scalars(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album.id))
    batch, changed = uuid.uuid7(), 0
    for photo in lock_rows(db, Photo, members):
        if not usable(photo) or photo.date_value is not None or photo.date_text:
            continue
        others = db.scalar(
            select(Suggestion.id)
            .where(
                Suggestion.photo_id == photo.id,
                Suggestion.field == "date",
                Suggestion.state == "open",
                Suggestion.origin != "album_period",
            )
            .limit(1)
        )
        suggestion = sync(db, photo, "date", wishes) if others is None else None
        if suggestion is not None and apply_to_photo(db, user, photo, suggestion, None, batch):
            photo.version += 1
            changed += 1
    return {"changed": changed, "batch_id": batch}


def undo_auto(
    db: Session, user: User, photo_ids: list[uuid.UUID] | None, album_id: uuid.UUID | None
) -> int:
    """Restores the dates that were saved unreviewed and forgets their origin.

    The suggestion that was saved is open again, so a person can still accept it. The undo is a
    person's write of the date, which also keeps the auto-save from taking it a second time.
    """
    if (photo_ids is None) == (album_id is None):
        raise refuse(422, "one_target_required")
    if album_id is not None:
        if db.get(Album, album_id) is None:
            raise refuse(404, "not_found")
        wanted = select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album_id)
    else:
        wanted = select(Photo.id).where(Photo.id.in_(photo_ids or []))
    autos = select(FieldOrigin.photo_id).where(
        FieldOrigin.field == "date", FieldOrigin.origin == "auto", FieldOrigin.photo_id.in_(wanted)
    )
    batch, undone = uuid.uuid7(), 0
    for photo in lock_rows(db, Photo, list(db.scalars(autos))):
        origin = db.get(FieldOrigin, (photo.id, "date"), populate_existing=True)
        s = db.get(Suggestion, origin.suggestion_id) if origin and origin.suggestion_id else None
        saved = db.scalars(
            select(ChangeLog)
            .where(
                ChangeLog.photo_id == photo.id,
                ChangeLog.field == "date",
                ChangeLog.changed_by.is_(None),
            )
            .order_by(ChangeLog.changed_at.desc(), ChangeLog.id.desc())
            .limit(1)
        ).first()
        if (
            not usable(photo)
            or origin is None
            or origin.origin != "auto"
            or s is None
            or s.state != "auto_saved"
            or saved is None
            or saved.new_value != field_value(photo, "date")
        ):
            continue
        # the write decides the open date suggestions as the person's; these were not rejected
        newer = list(
            db.scalars(
                select(Suggestion).where(
                    Suggestion.photo_id == photo.id,
                    Suggestion.field == "date",
                    Suggestion.state == "open",
                )
            )
        )
        write_field(db, photo, "date", saved.old_value, user.id, batch)
        clear_origin(db, photo.id, "date")
        db.execute(
            update(Suggestion)
            .where(Suggestion.id.in_([o.id for o in newer]))
            .values(state="replaced", decided_by=None, decided_at=None)
            .execution_options(synchronize_session=False)
        )
        for other in newer:
            db.expire(other)  # changed behind the loaded row
        s.state, s.decided_by, s.decided_at = "open", None, None
        photo.version += 1
        undone += 1
    return undone
