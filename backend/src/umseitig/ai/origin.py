import uuid

from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from umseitig.models import FIELD_ORIGINS, FieldOrigin, now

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


def set_origin(
    db: Session,
    photo_id: uuid.UUID,
    field: str,
    origin: str,
    user_id: uuid.UUID | None,
    suggestion_id: uuid.UUID | None = None,
) -> None:
    """Records who set the photo's current value of the field; other fields are not tracked.

    Call it whenever a write path changes the value. A value restored by an undo has no known
    origin any more and counts as `manual`. Only `auto` values may be replaced by an analysis.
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
