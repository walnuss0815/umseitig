from collections.abc import Collection
from uuid import UUID

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from umseitig.models import FieldOrigin, Reading, Suggestion


def delete_ai_rows(
    db: Session,
    *,
    photo_ids: Collection[UUID] = (),
    side_ids: Collection[UUID] = (),
    album_ids: Collection[UUID] = (),
) -> None:
    """Deletes the AI rows that hang on these photos, sides and albums; call it before the rows go.

    A field origin of a photo that stays only forgets a deleted suggestion.
    """
    doomed = select(Suggestion.id).where(
        or_(
            Suggestion.photo_id.in_(photo_ids),
            Suggestion.side_id.in_(side_ids),
            Suggestion.album_id.in_(album_ids),
        )
    )
    db.execute(delete(FieldOrigin).where(FieldOrigin.photo_id.in_(photo_ids)))
    db.execute(
        update(FieldOrigin).where(FieldOrigin.suggestion_id.in_(doomed)).values(suggestion_id=None)
    )
    db.execute(delete(Suggestion).where(Suggestion.id.in_(doomed)))
    db.execute(delete(Reading).where(Reading.side_id.in_(side_ids)))
