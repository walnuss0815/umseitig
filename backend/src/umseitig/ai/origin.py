"""Who set the current value of a photo field (`field_origin`).

Rules:

- Only `auto` values may be replaced by an analysis; `manual`, `accepted` and `merged` values are
  confirmed and never change.
- An empty value is never confirmed, so an empty field has no row. A write that leaves the field
  empty (a person clearing it, an undo restoring an empty value over an `auto` or `accepted` one)
  deletes the row, whatever it said, and the migration backfill creates none for an empty field.
  What counts as empty is `is_empty`; a rotation is never empty, 0 is a value.
- A value restored by an undo has no known origin any more and counts as `manual`. That holds for
  the undo of a duplicate merge too: the values the merge took are `merged`, the ones it gives back
  are `manual`, and a field it empties has no row.
- Only the fields in `ORIGIN_FIELDS` are tracked.
- A write of a person (any origin but `auto`, also one that empties the field) decides the open
  suggestions of that field as `ignored` (by that person), so the same result does not come back;
  the one that is accepted is marked by the caller afterwards. A different result of a later
  analysis may be suggested over the value. The analysis itself only ever `replaced`.
"""

import uuid
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from umseitig.library.history import field_value
from umseitig.models import FIELD_ORIGINS, FieldOrigin, Photo, PhotoSide, Suggestion, now

# the fields an analysis may suggest, named as in `change_log`; tags and albums never get one
ORIGIN_FIELDS = (
    "date",
    "back_text",
    "back_names",
    "caption",
    "place",
    "front.rotation",
    "back.rotation",
)
TEXT_FIELDS = ("back_text", "back_names", "caption")
# a suggestion field and the origin field of the value it would write; a rotation belongs to a
# side, so `origin_field` names it by the kind of side, and an album's `period` and `notes` have
# no photo field
ORIGIN_OF_SUGGESTION = {
    "date": "date",
    "back_text": "back_text",
    "names": "back_names",
    "caption": "caption",
    "place": "place",
}


def origin_field(field: str, side_kind: str | None) -> str | None:
    """The origin field for a suggestion field, None for the album fields."""
    if field in ORIGIN_OF_SUGGESTION:
        return ORIGIN_OF_SUGGESTION[field]
    if field == "rotation":
        if side_kind not in ("front", "back"):
            raise ValueError("a rotation needs its side kind")
        return f"{side_kind}.rotation"
    if field in ("period", "notes"):
        return None
    raise ValueError(f"unknown suggestion field {field!r}")


def is_empty(field: str, value: Any) -> bool:
    """Whether the value, as `history.field_value` reports it, holds nothing."""
    if field in TEXT_FIELDS:
        return not value
    if field == "date":
        return value["value"] is None and not value["text"]
    if field == "place":
        return not value["name"] and value["latitude"] is None
    return False


def set_origin(
    db: Session,
    photo_id: uuid.UUID,
    field: str,
    origin: str,
    user_id: uuid.UUID | None,
    suggestion_id: uuid.UUID | None = None,
) -> None:
    """Records who set the photo's current value of the field; other fields are not tracked.

    Call it whenever a write path changes the value to a non-empty one, see the module rules.
    """
    if field not in ORIGIN_FIELDS:
        return
    if origin not in FIELD_ORIGINS:
        raise ValueError(f"unknown origin {origin!r}")
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert
    values = {
        "origin": origin,
        "suggestion_id": suggestion_id,
        "set_by": user_id,
        "set_at": now(),
    }
    db.execute(
        insert(FieldOrigin)
        .values(photo_id=photo_id, field=field, **values)
        .on_conflict_do_update(index_elements=["photo_id", "field"], set_=values)
    )
    if origin != "auto":
        retire_open(db, photo_id, field, user_id)


def retire_open(db: Session, photo_id: uuid.UUID, field: str, user_id: uuid.UUID | None) -> None:
    """Ignores, for this person, the open suggestions for the origin field `field` of the photo."""
    kind, _, attribute = field.partition(".")
    if attribute == "rotation":
        sides = select(PhotoSide.id).where(PhotoSide.photo_id == photo_id, PhotoSide.kind == kind)
        where = [Suggestion.field == "rotation", Suggestion.side_id.in_(sides)]
    else:
        names = [name for name, of in ORIGIN_OF_SUGGESTION.items() if of == field]
        where = [Suggestion.photo_id == photo_id, Suggestion.field.in_(names)]
    db.execute(
        update(Suggestion)
        .where(Suggestion.state == "open", *where)
        .values(state="ignored", decided_by=user_id, decided_at=now())
        .execution_options(synchronize_session=False)
    )


def over_confirmed(photo: Photo, field: str, origin: str | None) -> bool:
    """Whether a suggestion for the origin field would replace a value nobody can vouch for as
    the analysis: one that is set and whose origin is anything but `auto` (or missing)."""
    if field.endswith(".rotation"):  # 0 is the default: only an origin row says it was set
        return origin not in (None, "auto")
    return not is_empty(field, field_value(photo, field)) and origin != "auto"


def is_confirmed(db: Session, photo_id: uuid.UUID, field: str) -> bool:
    """Whether the field holds a value that no analysis may change (anything but `auto`)."""
    origin = db.scalar(
        select(FieldOrigin.origin).where(
            FieldOrigin.photo_id == photo_id, FieldOrigin.field == field
        )
    )
    return origin is not None and origin != "auto"


def clear_origin(db: Session, photo_id: uuid.UUID, field: str) -> None:
    db.execute(
        delete(FieldOrigin).where(FieldOrigin.photo_id == photo_id, FieldOrigin.field == field)
    )


def record_person_write(
    db: Session,
    photo_id: uuid.UUID,
    field: str,
    value: Any,
    user_id: uuid.UUID | None,
    origin: str = "manual",
) -> None:
    """After a person (or an undo) changed the field to `value`: `origin`, or no row if empty."""
    if is_empty(field, value):
        clear_origin(db, photo_id, field)
        retire_open(db, photo_id, field, user_id)
    else:
        set_origin(db, photo_id, field, origin, user_id)
