from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from umseitig.models import FieldOrigin, PhotoSide, Reading, Suggestion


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


def move_backs(db: Session, moves: Sequence[tuple[UUID, UUID, UUID]]) -> None:
    """After backs changed photo, as (side, from photo, to photo): what a person decided about a
    back goes with it, the origin of its rotation and the suggestions made from its readings."""
    field = "back.rotation"
    held = {}
    for side_id, old, _ in moves:
        if row := db.get(FieldOrigin, (old, field)):
            held[side_id] = (row.origin, row.suggestion_id, row.set_by, row.set_at)
    for photo_id in {p for _, old, new in moves for p in (old, new)}:
        if row := db.get(FieldOrigin, (photo_id, field)):
            db.delete(row)
    db.flush()
    for side_id, _, new in moves:
        if side_id in held:
            origin, suggestion_id, set_by, set_at = held[side_id]
            db.add(
                FieldOrigin(
                    photo_id=new,
                    field=field,
                    origin=origin,
                    suggestion_id=suggestion_id,
                    set_by=set_by,
                    set_at=set_at,
                )
            )
        db.execute(
            update(Suggestion)
            .where(Suggestion.side_id == side_id)
            .values(photo_id=new)
            .execution_options(synchronize_session=False)
        )
    db.flush()


Held = dict[UUID, tuple[str, UUID | None, UUID | None, datetime]]


def hold_rotations(db: Session, sides: Iterable[PhotoSide], *, suggestions: bool = True) -> Held:
    """Takes the origin of the rotation of these sides out of their photos, before they move.

    A rotation origin belongs to a photo and a kind, but what it says belongs to the side. Give
    the result to `seat_rotations` once the sides have their new photo and kind. Pass
    `suggestions=False` when the suggestions go away, so the origin forgets them.
    """
    held: Held = {}
    for side in sides:
        if side.photo_id is None or side.kind not in ("front", "back"):
            continue
        key = (side.photo_id, f"{side.kind}.rotation")
        if row := db.get(FieldOrigin, key):
            held[side.id] = (
                row.origin,
                row.suggestion_id if suggestions else None,
                row.set_by,
                row.set_at,
            )
            db.delete(row)
    db.flush()
    return held


def seat_rotations(db: Session, held: Held, sides: Iterable[PhotoSide]) -> None:
    """Puts what `hold_rotations` took where the sides are now; a side that left its photo drops
    the origin, and one that arrives where an origin was left over replaces it.

    By design: an origin belongs to a photo and a field (`FieldOrigin`), and a waiting back has no
    photo, so a back that is detached and attached again starts without the marker that a person
    decided its rotation. The rotation itself stays on the side. What is lost is the warning on a
    later rotation suggestion; nothing is applied without a person accepting it. Keeping the marker
    would need a column on the side, which is not worth it for this rare path.
    """
    for side in sides:
        if side.photo_id is None or side.kind not in ("front", "back"):
            continue
        field = f"{side.kind}.rotation"
        db.execute(
            delete(FieldOrigin).where(
                FieldOrigin.photo_id == side.photo_id, FieldOrigin.field == field
            )
        )
        if side.id in held:
            origin, suggestion_id, set_by, set_at = held[side.id]
            db.add(
                FieldOrigin(
                    photo_id=side.photo_id,
                    field=field,
                    origin=origin,
                    suggestion_id=suggestion_id,
                    set_by=set_by,
                    set_at=set_at,
                )
            )
        db.execute(
            update(Suggestion)
            .where(Suggestion.side_id == side.id, Suggestion.photo_id.is_not(None))
            .values(photo_id=side.photo_id)
            .execution_options(synchronize_session=False)
        )
    db.flush()
