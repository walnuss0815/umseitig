import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.test_import_models import make_side, make_source
from tests.test_photos_api import bulk, day, history, patch, seed
from umseitig.ai.origin import (
    ORIGIN_FIELDS,
    ORIGIN_OF_SUGGESTION,
    is_empty,
    origin_field,
    set_origin,
)
from umseitig.ai.rows import delete_ai_rows
from umseitig.ai.settings import AUTO_SAVE_DATES_KEY, auto_save_dates
from umseitig.config import Settings
from umseitig.db import _config, migrate
from umseitig.library import trash
from umseitig.models import (
    SUGGESTION_FIELDS,
    AiReader,
    Album,
    AppSetting,
    ChangeLog,
    FieldOrigin,
    Photo,
    PhotoSide,
    Reading,
    Suggestion,
    User,
)

T1 = dt.datetime(2026, 3, 1, 9, tzinfo=dt.UTC)
T2 = dt.datetime(2026, 3, 2, 9, tzinfo=dt.UTC)
T3 = dt.datetime(2026, 3, 3, 9, tzinfo=dt.UTC)


def origins(db: Session, photo: Photo) -> dict[str, FieldOrigin]:
    db.expire_all()
    rows = db.scalars(select(FieldOrigin).where(FieldOrigin.photo_id == photo.id))
    return {r.field: r for r in rows}


def front_of(db: Session, photo: Photo) -> PhotoSide:
    return db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "front")
    ).one()


def reading(side: PhotoSide, **fields: Any) -> Reading:
    values = {
        "side_id": side.id,
        "task": "back",
        "model": "m",
        "prompt_version": "1",
        "edit_version": 0,
        **fields,
    }
    return Reading(**values)


def suggestion(**fields: Any) -> Suggestion:
    values = {"field": "caption", "value": "x", "value_key": "x", "origin": "model", **fields}
    return Suggestion(**values)


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


# --- model -----------------------------------------------------------------------------------


def test_new_tables_and_indexes_exist(engine: Engine) -> None:
    names = inspect(engine)
    assert {"ai_reader", "reading", "suggestion", "field_origin"} <= set(names.get_table_names())
    assert {i["name"] for i in names.get_indexes("suggestion")} == {
        "ix_suggestion_photo_id_state",
        "ix_suggestion_album_id_state",
    }
    assert {i["name"] for i in names.get_indexes("reading")} == {
        "ix_reading_side_id_task",
        "ix_reading_task_input",
    }


def test_the_ai_migration_follows_the_duplicates_one_on_a_single_head() -> None:
    script = ScriptDirectory.from_config(_config())
    assert script.get_heads() == ["0011"]
    assert [r.down_revision for r in script.walk_revisions()][:3] == ["0010", "0009", "0008"]


def test_reader_defaults_and_slot_rules(db: Session) -> None:
    reader = AiReader(slot="reader_1", url="http://models:8080", model="gemma")
    db.add(reader)
    db.commit()
    db.refresh(reader)
    assert (reader.enabled, reader.external_confirmed, reader.failures) == (True, False, 0)
    assert (reader.secret, reader.next_try_at, reader.last_seen_at, reader.last_error) == (
        None,
        None,
        None,
        None,
    )
    db.add(AiReader(slot="reader_1", url="u", model="m"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add(AiReader(slot="reader_3", url="u", model="m"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_reading_keeps_its_answer_and_checks_task(db: Session) -> None:
    side = front_of(db, seed(db))
    row = reading(side, reader_slot="reader_2", result={"text": "Sommer 74"}, raw_response="{}")
    db.add(row)
    db.commit()
    db.refresh(row)
    assert (row.result, row.error, row.created_at.tzinfo is not None) == (
        {"text": "Sommer 74"},
        None,
        True,
    )
    db.add(reading(side, result=None, error="schema"))
    db.commit()
    assert db.scalars(select(Reading.result).where(Reading.error == "schema")).one() is None
    for bad in ({"task": "poem"}, {"reader_slot": "reader_9"}):
        db.add(reading(side, **bad))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_suggestion_belongs_to_exactly_one_target(db: Session) -> None:
    photo, album = seed(db), Album(name="A")
    db.add(album)
    db.commit()
    for target in ({}, {"photo_id": photo.id, "album_id": album.id}):
        db.add(suggestion(**target))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    one, two = suggestion(photo_id=photo.id), suggestion(album_id=album.id, field="period")
    db.add_all([one, two])
    db.commit()
    assert (one.state, one.reading_ids) == ("open", [])


@pytest.mark.parametrize("bad", [{"field": "tags"}, {"origin": "guess"}, {"state": "maybe"}])
def test_suggestion_enumerations_are_checked(db: Session, bad: dict[str, str]) -> None:
    db.add(suggestion(photo_id=seed(db).id, **bad))
    with pytest.raises(IntegrityError):
        db.flush()


def test_field_origin_is_one_row_per_photo_and_field(db: Session) -> None:
    photo = seed(db)
    db.add(FieldOrigin(photo_id=photo.id, field="date", origin="manual"))
    db.commit()
    db.add(FieldOrigin(photo_id=photo.id, field="date", origin="auto"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add(FieldOrigin(photo_id=photo.id, field="caption", origin="confirmed"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_auto_save_is_off_until_an_admin_turns_it_on(db: Session) -> None:
    assert auto_save_dates(db) is False
    db.add(AppSetting(key=AUTO_SAVE_DATES_KEY, value=True))
    db.commit()
    assert auto_save_dates(db) is True
    db.get_one(AppSetting, AUTO_SAVE_DATES_KEY).value = False
    db.commit()
    assert auto_save_dates(db) is False
    db.get_one(AppSetting, AUTO_SAVE_DATES_KEY).value = "yes"
    db.commit()
    assert auto_save_dates(db) is False


# --- migration -------------------------------------------------------------------------------


def test_backfill_marks_every_value_a_person_set_as_manual(
    settings: Settings, engine: Engine, db: Session, make_user: Callable[..., User]
) -> None:
    anna, bob = make_user("editor", username="anna"), make_user("editor", username="bob")
    edited = seed(db, caption="new")
    held = seed(db, date=day(1974), date_text="1974", back_text="Oma", place_name="Rom")
    untouched = seed(db)
    system = seed(db, caption="from the system")
    cleared = seed(db)  # typed once, emptied again: an empty value is never confirmed
    blank = seed(db, caption="", back_text="", date_text="", place_name="")

    def change(photo: Photo, field: str, by: User | None, at: dt.datetime) -> None:
        db.add(
            ChangeLog(
                photo_id=photo.id, field=field, changed_by=by.id if by else None, changed_at=at
            )
        )

    change(edited, "caption", anna, T1)
    change(edited, "caption", bob, T3)
    change(edited, "caption", anna, T2)  # the order of the rows does not matter, the time does
    change(edited, "date", anna, T1)  # no date any more
    change(edited, "front.rotation", bob, T2)
    for ignored in ("tags", "albums", "front.crop", "own_description"):
        change(edited, ignored, anna, T1)
    change(held, "place", bob, T2)
    change(system, "caption", None, T1)
    change(cleared, "caption", anna, T1)
    change(cleared, "place", anna, T2)
    change(blank, "caption", anna, T1)
    db.commit()
    held_stamp = db.get_one(Photo, held.id).updated_at
    system_stamp = db.get_one(Photo, system.id).updated_at
    db.rollback()  # an open transaction would block the DDL on PostgreSQL

    command.downgrade(_config(settings.database_url), "0007")
    assert "field_origin" not in inspect(engine).get_table_names()
    migrate(settings.database_url)

    got = {
        (p, f): (o, by, at)
        for p, f, o, by, at in db.execute(
            select(
                FieldOrigin.photo_id,
                FieldOrigin.field,
                FieldOrigin.origin,
                FieldOrigin.set_by,
                FieldOrigin.set_at,
            )
        )
    }
    assert got == {
        (edited.id, "caption"): ("manual", bob.id, T3),
        (edited.id, "front.rotation"): ("manual", bob.id, T2),
        # a value without a change log entry had a person behind it too, only an unknown one
        (held.id, "date"): ("manual", None, held_stamp),
        (held.id, "back_text"): ("manual", None, held_stamp),
        (held.id, "place"): ("manual", bob.id, T2),
        (system.id, "caption"): ("manual", None, system_stamp),
    }
    assert {untouched.id, cleared.id, blank.id}.isdisjoint({p for p, _ in got})


def test_downgrade_removes_the_ai_tables_and_keeps_the_library(
    settings: Settings, engine: Engine, db: Session
) -> None:
    photo = seed(db, caption="kept")
    db.add(FieldOrigin(photo_id=photo.id, field="caption", origin="manual"))
    db.commit()
    db.close()
    command.downgrade(_config(settings.database_url), "0007")
    tables = set(inspect(engine).get_table_names())
    assert not tables & {"ai_reader", "reading", "suggestion", "field_origin"}
    assert db.scalars(select(Photo.caption)).all() == ["kept"]
    db.rollback()
    migrate(settings.database_url)
    assert db.scalars(select(FieldOrigin.field)).all() == ["caption"]


# --- set_origin ------------------------------------------------------------------------------


def _add(db: Session, row: Suggestion) -> uuid.UUID:
    db.add(row)
    db.flush()
    return row.id


def test_set_origin_replaces_the_row(db: Session, make_user: Callable[..., User]) -> None:
    user, photo = make_user("editor"), seed(db)
    set_origin(db, photo.id, "date", "auto", None)
    row = origins(db, photo)["date"]
    assert (row.origin, row.set_by, row.suggestion_id) == ("auto", None, None)
    first = db.get_one(Suggestion, _add(db, suggestion(photo_id=photo.id)))
    set_origin(db, photo.id, "date", "accepted", user.id, first.id)
    row = origins(db, photo)["date"]
    assert (row.origin, row.set_by, row.suggestion_id) == ("accepted", user.id, first.id)
    set_origin(db, photo.id, "date", "merged", user.id)
    assert origins(db, photo)["date"].origin == "merged"
    assert origins(db, photo)["date"].suggestion_id is None
    assert len(origins(db, photo)) == 1


def test_set_origin_tracks_only_what_an_analysis_may_write(db: Session) -> None:
    photo = seed(db)
    for field in ("tags", "albums", "own_description", "front.crop"):
        set_origin(db, photo.id, field, "manual", None)
    assert origins(db, photo) == {}
    for field in ORIGIN_FIELDS:
        set_origin(db, photo.id, field, "manual", None)
    assert set(origins(db, photo)) == set(ORIGIN_FIELDS)


def test_set_origin_refuses_an_unknown_origin(db: Session) -> None:
    with pytest.raises(ValueError, match="unknown origin"):
        set_origin(db, seed(db).id, "date", "guessed", None)


# --- the write paths -------------------------------------------------------------------------


def test_patch_marks_what_it_changed_as_manual(api: TestClient, db: Session) -> None:
    photo = seed(db, caption="same")
    editor = db.scalars(select(User)).one()
    set_origin(db, photo.id, "caption", "auto", None)
    set_origin(db, photo.id, "back_text", "auto", None)
    db.commit()
    response = patch(
        api, photo, caption="same", back_text="Oma", date_text="Sommer 74", place={"name": "Rom"}
    )
    assert response.status_code == 200, response.text
    found = origins(db, photo)
    assert {f: (o.origin, o.set_by) for f, o in found.items()} == {
        "caption": ("auto", None),  # not changed: still what an analysis wrote
        "back_text": ("manual", editor.id),
        "date": ("manual", editor.id),
        "place": ("manual", editor.id),
    }


def test_patch_of_other_fields_leaves_no_origin(api: TestClient, db: Session) -> None:
    photo = seed(db)
    assert patch(api, photo, own_description="d", tags=["a"]).status_code == 200
    assert origins(db, photo) == {}


def test_bulk_marks_every_photo(api: TestClient, db: Session) -> None:
    photos = [seed(db) for _ in range(3)]
    assert bulk(api, photos, date_text="1974", place={"name": "Rome"}).status_code == 200
    for photo in photos:
        assert {f: o.origin for f, o in origins(db, photo).items()} == {
            "date": "manual",
            "place": "manual",
        }


def test_undo_of_an_automatic_value_is_manual(api: TestClient, db: Session) -> None:
    photo = seed(db, caption="typed")
    assert patch(api, photo, caption="read").status_code == 200
    set_origin(db, photo.id, "caption", "auto", None)  # as if an analysis had written it
    db.commit()
    change = history(api, photo)[0]
    assert api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]}).is_success
    db.expire_all()
    assert db.get_one(Photo, photo.id).caption == "typed"
    assert origins(db, photo)["caption"].origin == "manual"


def test_batch_undo_is_manual_too(api: TestClient, db: Session) -> None:
    photos = [seed(db, date=day(1980), date_text="1980") for _ in range(2)]
    batch = bulk(api, photos, date_text="1974").json()["batch_id"]
    for photo in photos:
        set_origin(db, photo.id, "date", "accepted", None)
    db.commit()
    assert api.post(f"/api/v1/changes/{batch}/undo").status_code == 200
    for photo in photos:
        assert origins(db, photo)["date"].origin == "manual"


def test_rotating_a_side_is_manual(api: TestClient, db: Session) -> None:
    photo = seed(db, back=True)
    back = db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "back")
    ).one()
    response = api.patch(f"/api/v1/sides/{back.id}", json={"rotation": 90, "version": 1})
    assert response.status_code == 200, response.text
    assert {f: o.origin for f, o in origins(db, photo).items()} == {"back.rotation": "manual"}


@pytest.mark.parametrize("current", ["manual", "accepted", "auto", "merged"])
def test_clearing_a_field_removes_its_origin(api: TestClient, db: Session, current: str) -> None:
    photo = seed(db, caption="x", back_text="y", date=day(1974), date_text="1974", place_name="Rom")
    for field in ("caption", "back_text", "date", "place"):
        set_origin(db, photo.id, field, current, None)
    db.commit()
    response = patch(api, photo, caption=None, date_text=None, place=None)
    assert response.status_code == 200, response.text
    assert set(origins(db, photo)) == {"back_text"}  # a field left alone keeps its origin


def test_clearing_by_bulk_removes_the_origin(api: TestClient, db: Session) -> None:
    photos = [seed(db, place_name="Rom") for _ in range(2)]
    for photo in photos:
        set_origin(db, photo.id, "place", "accepted", None)
    db.commit()
    assert bulk(api, photos, place=None).status_code == 200
    assert all(origins(db, photo) == {} for photo in photos)


@pytest.mark.parametrize("current", ["auto", "accepted"])
def test_an_undo_to_an_empty_value_removes_the_origin(
    api: TestClient, db: Session, current: str
) -> None:
    photo = seed(db)
    assert patch(api, photo, caption="read", date_text="1974").status_code == 200
    for field in ("caption", "date"):
        set_origin(db, photo.id, field, current, None)
    db.commit()
    for change in history(api, photo):
        assert api.post(
            f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]}
        ).is_success
    db.expire_all()
    assert db.get_one(Photo, photo.id).caption is None
    assert origins(db, photo) == {}


def test_a_rotation_back_to_zero_keeps_its_origin(api: TestClient, db: Session) -> None:
    photo = seed(db)
    front = front_of(db, photo)
    for version, rotation in ((1, 90), (2, 0)):
        response = api.patch(
            f"/api/v1/sides/{front.id}", json={"rotation": rotation, "version": version}
        )
        assert response.status_code == 200, response.text
    assert origins(db, photo)["front.rotation"].origin == "manual"


@pytest.mark.parametrize(
    ("field", "value", "empty"),
    [
        ("caption", None, True),
        ("caption", "", True),
        ("caption", "x", False),
        ("back_names", "", True),
        ("date", {"value": None, "precision": None, "approximate": False, "text": None}, True),
        ("date", {"value": None, "precision": None, "approximate": False, "text": ""}, True),
        ("date", {"value": None, "precision": None, "approximate": False, "text": "13.5."}, False),
        ("date", {"value": "1974-06-01T12:00:00", "precision": "year", "text": None}, False),
        ("place", {"name": None, "latitude": None, "longitude": None}, True),
        ("place", {"name": "", "latitude": None, "longitude": None}, True),
        ("place", {"name": None, "latitude": 1.0, "longitude": 2.0}, False),
        ("place", {"name": "Rom", "latitude": None, "longitude": None}, False),
        ("front.rotation", 0, False),
        ("back.rotation", 90, False),
    ],
)
def test_which_values_are_empty(field: str, value: Any, empty: bool) -> None:
    assert is_empty(field, value) is empty


# --- deleting --------------------------------------------------------------------------------


def with_ai_rows(db: Session, photo: Photo) -> tuple[PhotoSide, Suggestion]:
    side = front_of(db, photo)
    row = reading(side)
    db.add(row)
    db.flush()
    found = suggestion(photo_id=photo.id, side_id=side.id, reading_ids=[str(row.id)])
    db.add(found)
    db.flush()
    db.add(
        FieldOrigin(photo_id=photo.id, field="caption", origin="accepted", suggestion_id=found.id)
    )
    db.commit()
    return side, found


def test_purging_a_photo_deletes_its_ai_rows(db: Session, settings: Settings) -> None:
    photo, other = seed(db, deleted=True), seed(db)
    with_ai_rows(db, photo)
    with_ai_rows(db, other)
    assert trash.purge(db, settings.data_dir, T1, [photo.id]) is None
    assert {r.side_id for r in db.scalars(select(Reading))} == {front_of(db, other).id}
    assert [s.photo_id for s in db.scalars(select(Suggestion))] == [other.id]
    assert [o.photo_id for o in db.scalars(select(FieldOrigin))] == [other.id]


def test_deleting_an_album_deletes_its_envelope_readings_and_suggestions(
    api: TestClient, db: Session
) -> None:
    source = make_source(db)
    envelope = make_side(source, 0, kind="envelope")
    db.add(envelope)
    db.flush()
    album = Album(name="A", envelope_side_id=envelope.id)
    db.add(album)
    db.flush()
    db.add_all([reading(envelope, task="envelope"), suggestion(album_id=album.id, field="notes")])
    db.commit()
    assert api.delete(f"/api/v1/albums/{album.id}").status_code == 204
    assert db.scalars(select(Reading)).all() == []
    assert db.scalars(select(Suggestion)).all() == []


def test_a_side_that_goes_keeps_the_origin_of_a_photo_that_stays(db: Session) -> None:
    photo = seed(db, back=True)
    back = db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "back")
    ).one()
    found = suggestion(photo_id=photo.id, side_id=back.id)
    db.add_all([reading(back), found])
    db.flush()
    db.add(
        FieldOrigin(photo_id=photo.id, field="caption", origin="accepted", suggestion_id=found.id)
    )
    db.commit()
    delete_ai_rows(db, side_ids=[back.id])
    db.commit()
    assert db.scalars(select(Reading)).all() == []
    assert db.scalars(select(Suggestion)).all() == []
    assert origins(db, photo)["caption"].suggestion_id is None


# --- suggestion fields and origin fields -----------------------------------------------------


@pytest.mark.parametrize(
    ("field", "kind", "expected"),
    [
        ("date", None, "date"),
        ("back_text", None, "back_text"),
        ("names", None, "back_names"),
        ("caption", None, "caption"),
        ("place", None, "place"),
        ("rotation", "front", "front.rotation"),
        ("rotation", "back", "back.rotation"),
        ("period", None, None),
        ("notes", None, None),
    ],
)
def test_a_suggestion_field_maps_to_its_origin_field(
    field: str, kind: str | None, expected: str | None
) -> None:
    assert origin_field(field, kind) == expected
    assert expected is None or expected in ORIGIN_FIELDS


def test_every_suggestion_field_maps_and_a_rotation_needs_its_side() -> None:
    mapped = {f for f in SUGGESTION_FIELDS if f not in ("rotation", "period", "notes")}
    assert mapped == set(ORIGIN_OF_SUGGESTION)
    assert {f for f in ORIGIN_FIELDS if not f.endswith(".rotation")} == set(
        ORIGIN_OF_SUGGESTION.values()
    )
    with pytest.raises(ValueError, match="side"):
        origin_field("rotation", None)
    with pytest.raises(ValueError, match="unknown"):
        origin_field("tags", None)


def test_deleting_an_album_keeps_the_readings_of_other_sides(api: TestClient, db: Session) -> None:
    source = make_source(db)
    mine, theirs = (make_side(source, n, kind="envelope") for n in (0, 1))
    db.add_all([mine, theirs])
    db.flush()
    album = Album(name="A", envelope_side_id=mine.id)
    other = Album(name="B", envelope_side_id=theirs.id)
    photo = seed(db)
    db.add_all([album, other])
    db.flush()
    db.add_all(
        [
            reading(mine, task="envelope"),
            reading(theirs, task="envelope"),
            reading(front_of(db, photo)),
            suggestion(album_id=album.id, field="notes"),
            suggestion(album_id=other.id, field="notes"),
        ]
    )
    db.commit()
    assert api.delete(f"/api/v1/albums/{album.id}").status_code == 204
    assert {r.side_id for r in db.scalars(select(Reading))} == {theirs.id, front_of(db, photo).id}
    assert [s.album_id for s in db.scalars(select(Suggestion))] == [other.id]
