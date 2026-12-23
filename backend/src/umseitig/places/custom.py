import uuid
from collections.abc import Iterable

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from umseitig.ai.prompts import MAX_KNOWN
from umseitig.models import CustomPlace
from umseitig.places.backfill import MARKER, newest_place, schedule_places_backfill
from umseitig.places.normalise import place_key
from umseitig.settings_store import delete_setting


def lock_names(db: Session) -> None:
    """Serialises writers, so two requests cannot both pass the uniqueness check."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE custom_place IN SHARE ROW EXCLUSIVE MODE"))
    else:  # SQLite: a no-op write takes its write lock
        db.execute(text("UPDATE custom_place SET version = version WHERE 1 = 0"))


def taken(db: Session, names: Iterable[str], *, other_than: uuid.UUID | None) -> bool:
    """Whether another place already has one of the names as its name or alias."""
    keys = {place_key(n) for n in names}
    query = select(CustomPlace.name, CustomPlace.aliases)
    if other_than is not None:
        query = query.where(CustomPlace.id != other_than)
    return any(
        keys & {place_key(n) for n in (name, *aliases)} for name, aliases in db.execute(query)
    )


def known_places(db: Session, limit: int = MAX_KNOWN) -> list[str]:
    """Names, then aliases, of each place, the most recently changed place first."""
    found: dict[str, str] = {}
    for name, aliases in db.execute(
        select(CustomPlace.name, CustomPlace.aliases).order_by(CustomPlace.updated_at.desc())
    ):
        for n in (name, *aliases):
            found.setdefault(place_key(n), n)
    return list(found.values())[:limit]


def reset_backfill(db: Session) -> None:
    """After places or their names changed: saved names may find a place now."""
    delete_setting(db, MARKER)
    # a key of its own: a backfill that is running would dedupe the fixed one, and may be past
    # its last check already
    schedule_places_backfill(db, f"places.backfill:{newest_place(db)}")
