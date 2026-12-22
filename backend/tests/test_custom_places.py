from typing import Any

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.modelhelpers import MODEL
from tests.suggesthelpers import make_photo
from umseitig.config import Settings
from umseitig.db import _config, migrate
from umseitig.models import CustomPlace, Reading, Suggestion


def synonym(**fields: Any) -> Reading:
    values: dict[str, Any] = {
        "side_id": None,
        "input": "oma's",
        "task": "place_synonym",
        "reader_slot": "reader_1",
        "model": MODEL,
        "prompt_version": "place_synonym-1",
        "edit_version": 0,
        "result": {"place_id": None},
    }
    return Reading(**{**values, **fields})


def test_a_custom_place_keeps_name_aliases_and_coordinates(db: Session) -> None:
    place = CustomPlace(
        name="Grandma's house", aliases=["Oma's", "Omas Haus"], latitude=51.1, longitude=17.0
    )
    db.add(place)
    db.commit()
    db.expire_all()
    assert (place.name, place.aliases, place.latitude, place.longitude, place.version) == (
        "Grandma's house",
        ["Oma's", "Omas Haus"],
        51.1,
        17.0,
        1,
    )


@pytest.mark.parametrize(
    ("name", "latitude", "longitude"),
    [("", 1.0, 2.0), ("A", None, 2.0), ("A", 1.0, None), ("A", 91.0, 2.0), ("A", 1.0, -181.0)],
)
def test_a_custom_place_needs_a_name_and_valid_coordinates(
    db: Session, name: str, latitude: float | None, longitude: float | None
) -> None:
    db.add(CustomPlace(name=name, aliases=[], latitude=latitude, longitude=longitude))
    with pytest.raises(IntegrityError):
        db.flush()


def test_a_place_synonym_reading_has_an_input_and_no_side(db: Session) -> None:
    db.add(synonym())
    db.commit()
    assert db.scalars(select(Reading.input)).all() == ["oma's"]
    db.add(synonym(input=None, task="back", prompt_version="back-2"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_every_other_reading_keeps_its_side_and_no_input(db: Session, settings: Settings) -> None:
    side = make_photo(db, settings).back
    db.add(synonym(side_id=side.id))  # a synonym has no side
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add(synonym(input=None))  # a synonym needs its input
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add(synonym(side_id=side.id, input="x", task="back"))  # a side reading has no input
    with pytest.raises(IntegrityError):
        db.flush()


def test_lookup_is_a_suggestion_origin(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    db.add(
        Suggestion(
            photo_id=s.photo.id,
            field="place",
            value={"name": "Breslau"},
            value_key="id:1",
            origin="lookup",
            reading_ids=[],
        )
    )
    db.commit()
    assert db.scalars(select(Suggestion.origin)).all() == ["lookup"]


def test_downgrade_drops_custom_places_and_synonyms(
    settings: Settings, engine: Engine, db: Session
) -> None:
    s = make_photo(db, settings)
    db.add_all(
        [
            CustomPlace(name="Oma", aliases=[], latitude=1.0, longitude=2.0),
            synonym(),
            Suggestion(
                photo_id=s.photo.id,
                field="place",
                value={"name": "Breslau"},
                value_key="id:1",
                origin="lookup",
                reading_ids=[],
            ),
            Reading(
                side_id=s.back.id,
                task="back",
                reader_slot="reader_1",
                model=MODEL,
                prompt_version="back-2",
                edit_version=0,
            ),
        ]
    )
    db.commit()
    db.close()
    command.downgrade(_config(settings.database_url), "0009")
    assert "custom_place" not in inspect(engine).get_table_names()
    columns = {c["name"]: c for c in inspect(engine).get_columns("reading")}
    assert "input" not in columns
    assert columns["side_id"]["nullable"] is False
    assert db.scalars(select(Suggestion.origin)).all() == ["model"]
    assert db.scalars(select(Reading.task)).all() == ["back"]
    db.rollback()
    migrate(settings.database_url)
    assert "custom_place" in inspect(engine).get_table_names()
