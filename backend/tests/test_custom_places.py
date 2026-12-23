import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.modelhelpers import MODEL
from tests.suggesthelpers import make_album, make_photo
from umseitig.config import Settings
from umseitig.db import _config, migrate
from umseitig.models import ChangeLog, CustomPlace, Photo, Reading, Suggestion
from umseitig.places.custom import known_places, lock_names, taken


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
            Suggestion(
                photo_id=s.photo.id,
                field="place",
                value={"name": "Oma", "latitude": 1.0, "longitude": 2.0, "source": "custom"},
                value_key="custom:x",
                origin="model",
                reading_ids=[],
            ),
            Suggestion(
                photo_id=s.photo.id,
                field="caption",
                value="Oma",
                value_key="oma",
                origin="model",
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
    states = {s.value_key: s.state for s in db.scalars(select(Suggestion))}
    assert states == {"id:1": "open", "custom:x": "replaced", "oma": "open"}
    assert set(db.scalars(select(Suggestion.origin))) == {"model"}
    assert db.scalars(select(Reading.task)).all() == ["back"]
    db.rollback()
    migrate(settings.database_url)
    assert "custom_place" in inspect(engine).get_table_names()


BODY = {"name": "Grandma's house", "aliases": ["Oma's"], "latitude": 51.1, "longitude": 17.0}
URL = "/api/v1/custom-places"


def test_create_list_and_delete(login_as: Callable[[str], TestClient], db: Session) -> None:
    editor = login_as("editor")
    created = editor.post(URL, json=BODY)
    assert created.status_code == 201
    assert login_as("viewer").get(URL).json()[0]["aliases"] == ["Oma's"]
    # login_as cannot make the editor twice; sign in again as the one it made
    login = {"username": "editor", "password": "password123"}
    assert editor.post("/api/v1/auth/login", json=login).status_code == 200
    assert editor.delete(f"{URL}/{created.json()['id']}").status_code == 204
    assert editor.get(URL).json() == []


def test_deleting_a_place_leaves_photos_and_albums_alone(
    login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    where: dict[str, Any] = {"place_name": "Oma's", "latitude": 51.1, "longitude": 17.0}
    photo = make_photo(db, settings, **where).photo
    album = make_album(db, **where)
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    assert editor.delete(f"{URL}/{place['id']}").status_code == 204
    db.expire_all()
    assert (photo.place_name, photo.latitude, photo.longitude, photo.version) == (
        "Oma's",
        51.1,
        17.0,
        1,
    )
    assert (album.place_name, album.latitude, album.longitude) == ("Oma's", 51.1, 17.0)


@pytest.mark.parametrize(
    "clash",
    [{"name": "GROSSMUTTERS GARTEN", "aliases": []}, {"name": "Neu", "aliases": ["oma’s"]}],
)
def test_a_name_differing_only_in_spelling_is_taken(
    login_as: Callable[[str], TestClient], db: Session, clash: dict[str, Any]
) -> None:
    editor = login_as("editor")
    editor.post(URL, json=BODY)
    editor.post(URL, json=BODY | {"name": "Großmutters Garten", "aliases": []})
    r = editor.post(URL, json=BODY | clash)
    assert (r.status_code, r.json()["detail"]) == (409, "place_name_taken")


def test_an_alias_equal_to_the_own_name_is_dropped(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    r = login_as("editor").post(URL, json=BODY | {"aliases": ["grandma’s HOUSE", "Oma's", "oma's"]})
    assert (r.status_code, r.json()["aliases"]) == (201, ["Oma's"])


def test_alias_add_is_idempotent_and_refuses_other_places_names(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    editor.post(URL, json=BODY | {"name": "Park", "aliases": []})
    url = f"{URL}/{place['id']}/aliases"
    r = editor.post(url, json={"alias": "Omas Haus"})
    assert (r.status_code, r.json()["aliases"], r.json()["version"]) == (
        200,
        ["Oma's", "Omas Haus"],
        2,
    )
    r = editor.post(url, json={"alias": "omas haus"})
    assert (r.status_code, r.json()["aliases"], r.json()["version"]) == (
        200,
        ["Oma's", "Omas Haus"],
        2,
    )
    r = editor.post(url, json={"alias": "PARK"})
    assert (r.status_code, r.json()["detail"]) == (409, "place_name_taken")


def test_an_alias_beyond_fifty_is_refused(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    editor = login_as("editor")
    aliases = [f"Alias {i}" for i in range(50)]
    place = editor.post(URL, json=BODY | {"aliases": aliases}).json()
    url = f"{URL}/{place['id']}/aliases"
    assert editor.post(url, json={"alias": "Alias 3"}).status_code == 200  # already there
    r = editor.post(url, json={"alias": "Alias 50"})
    assert (r.status_code, r.json()["detail"]) == (422, "too_many_aliases")
    many = BODY | {"name": "B", "aliases": [f"B {i}" for i in range(51)]}
    assert editor.post(URL, json=many).status_code == 422


def test_patch_checks_the_version(login_as: Callable[[str], TestClient], db: Session) -> None:
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    url = f"{URL}/{place['id']}"
    r = editor.patch(url, json={"version": 1, "aliases": ["X"]})
    assert (r.status_code, r.json()["place"]["version"], r.json()["photo_count"]) == (200, 2, 0)
    r = editor.patch(url, json={"version": 1, "aliases": ["Y"]})
    assert (r.status_code, r.json()["detail"]) == (409, "version_conflict")
    assert r.json()["current"]["aliases"] == ["X"]


def test_patch_takes_both_coordinates_or_none(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    r = editor.patch(f"{URL}/{place['id']}", json={"version": 1, "latitude": 3.0})
    assert r.status_code == 422


def test_viewers_cannot_change_custom_places(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    place = login_as("editor").post(URL, json=BODY).json()
    viewer = login_as("viewer")
    url = f"{URL}/{place['id']}"
    assert viewer.post(URL, json=BODY).status_code == 403
    assert viewer.patch(url, json={"version": 1, "name": "X"}).status_code == 403
    assert viewer.delete(url).status_code == 403
    assert viewer.post(f"{url}/aliases", json={"alias": "X"}).status_code == 403


def test_known_places_lists_names_then_aliases_recent_first(db: Session) -> None:
    for name, aliases, day in [("Old", ["Oma's"], 1), ("New", ["Neu", "OMA’S"], 2)]:
        db.add(
            CustomPlace(
                name=name,
                aliases=aliases,
                latitude=1.0,
                longitude=2.0,
                updated_at=datetime(2026, 1, day, tzinfo=UTC),
            )
        )
    db.commit()
    assert known_places(db) == ["New", "Neu", "OMA’S", "Old"]
    assert known_places(db, limit=2) == ["New", "Neu"]


@pytest.mark.parametrize("empty", ["-", "—", "- – -"])
def test_a_name_with_nothing_left_after_folding_is_refused(
    login_as: Callable[[str], TestClient], db: Session, empty: str
) -> None:
    editor = login_as("editor")
    for body in (BODY | {"name": empty}, BODY | {"aliases": [empty]}):
        r = editor.post(URL, json=body)
        assert (r.status_code, r.json()["detail"]) == (422, "place_name_empty")
    place = editor.post(URL, json=BODY).json()
    r = editor.patch(f"{URL}/{place['id']}", json={"version": 1, "name": empty})
    assert (r.status_code, r.json()["detail"]) == (422, "place_name_empty")
    r = editor.patch(f"{URL}/{place['id']}", json={"version": 1, "aliases": [empty]})
    assert (r.status_code, r.json()["detail"]) == (422, "place_name_empty")
    r = editor.post(f"{URL}/{place['id']}/aliases", json={"alias": empty})
    assert (r.status_code, r.json()["detail"]) == (422, "place_name_empty")
    assert editor.get(URL).json()[0]["version"] == 1


def test_patch_onto_another_places_name_is_taken_and_a_rename_frees_the_old_one(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    editor = login_as("editor")
    first = editor.post(URL, json=BODY).json()
    second = editor.post(URL, json=BODY | {"name": "Park", "aliases": ["Wald"]}).json()
    url = f"{URL}/{second['id']}"
    for change in ({"name": "GRANDMA’S house"}, {"aliases": ["oma's"]}):
        r = editor.patch(url, json={"version": 1} | change)
        assert (r.status_code, r.json()["detail"]) == (409, "place_name_taken")
    assert (
        editor.patch(f"{URL}/{first['id']}", json={"version": 1, "name": "Haus"}).status_code == 200
    )
    r = editor.post(URL, json=BODY | {"name": "Grandma's house", "aliases": []})
    assert r.status_code == 201
    assert editor.post(URL, json=BODY | {"name": "Wald", "aliases": []}).status_code == 409


def test_an_unknown_place_is_not_found(login_as: Callable[[str], TestClient], db: Session) -> None:
    editor = login_as("editor")
    url = f"{URL}/{uuid.uuid4()}"
    assert editor.patch(url, json={"version": 1, "name": "X"}).status_code == 404
    assert editor.delete(url).status_code == 404
    assert editor.post(f"{url}/aliases", json={"alias": "X"}).status_code == 404


def test_two_writers_cannot_both_take_the_same_new_name(engine: Engine) -> None:
    """The first writer holds the lock between its check and its insert; the second must wait."""
    checked = threading.Event()
    results: list[str] = []

    def write(name: str, *, hold: bool) -> None:
        with Session(engine) as session:
            lock_names(session)
            free = not taken(session, [name], other_than=None)
            if hold:
                checked.set()
                time.sleep(1)  # the other writer reaches its check in this time
            if free:
                session.add(CustomPlace(name=name, aliases=[], latitude=1.0, longitude=2.0))
            session.commit()
            results.append(f"{hold}:{free}")

    first = threading.Thread(target=write, args=("Oma's",), kwargs={"hold": True})
    first.start()
    assert checked.wait(timeout=10)
    second = threading.Thread(target=write, args=("OMA’S",), kwargs={"hold": False})
    second.start()
    first.join()
    second.join()
    assert sorted(results) == ["False:False", "True:True"]


OLD = {"name": "Grandma's house", "latitude": 51.1, "longitude": 17.0}
OLD_SPOT = {"latitude": 51.1, "longitude": 17.0}
UNDO = "/api/v1/changes/{}/undo"


def spot(photo: Photo) -> tuple[str | None, float | None, float | None]:
    return photo.place_name, photo.latitude, photo.longitude


def photo_at(db: Session, name: str | None, *, at: bool = True, **fields: Any) -> Photo:
    photo = Photo(
        visible=True,
        place_name=name,
        latitude=51.1 if at else None,
        longitude=17.0 if at else None,
        **fields,
    )
    db.add(photo)
    db.commit()
    return photo


def test_patch_counts_the_photos_an_apply_would_change_and_lists_albums(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    for name, at, gone in [
        ("Grandma's house", True, False),
        ("Oma's", True, False),
        ("Grandma's house", False, False),
        ("Grandma's house", True, True),
    ]:
        photo_at(db, name, at=at, deleted_at=datetime.now(UTC) if gone else None)
    album = make_album(db, place_name="Oma", latitude=51.1, longitude=17.0)
    make_album(db, place_name="Elsewhere", latitude=1.0, longitude=2.0)
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    url = f"{URL}/{place['id']}"
    r = editor.patch(url, json={"version": 1, "name": "Omas Haus"})
    assert (r.status_code, r.json()["photo_count"]) == (200, 1)
    assert r.json()["albums"] == [{"id": str(album.id), "name": "Album"}]
    r = editor.patch(url, json={"version": 2, "latitude": 51.2, "longitude": 17.1})
    assert r.json()["photo_count"] == 2
    r = editor.patch(url, json={"version": 3, "aliases": ["Oma"]})
    assert (r.json()["photo_count"], r.json()["albums"]) == (0, [])


def test_apply_moves_and_renames_only_what_it_should(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    a = photo_at(db, "Grandma's house")
    b = photo_at(db, "Oma's")
    c = photo_at(db, "Grandma's house", at=False)
    d = photo_at(db, "Grandma's house", deleted_at=datetime.now(UTC))
    album = make_album(db, place_name="Grandma's house", latitude=51.1, longitude=17.0)
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    patch = {"version": 1, "name": "Omas Haus", "latitude": 51.2, "longitude": 17.1}
    editor.patch(f"{URL}/{place['id']}", json=patch)
    r = editor.post(f"{URL}/{place['id']}/apply", json={"old": OLD})
    out = r.json()
    assert (r.status_code, out["changed"], out["remaining"]) == (200, 2, 0)
    assert out["albums"] == [{"id": str(album.id), "name": "Album"}]
    db.expire_all()
    assert spot(a) == ("Omas Haus", 51.2, 17.1)
    assert spot(b) == ("Oma's", 51.2, 17.1)
    assert spot(c) == ("Grandma's house", None, None)
    assert spot(d) == ("Grandma's house", 51.1, 17.0)
    assert (album.place_name, album.latitude, album.longitude) == ("Grandma's house", 51.1, 17.0)
    changes = db.scalars(select(ChangeLog)).all()
    assert [str(c.batch_id) for c in changes] == [out["batch_id"]] * 2
    assert editor.post(UNDO.format(out["batch_id"])).status_code == 200
    db.expire_all()
    assert spot(a) == ("Grandma's house", 51.1, 17.0)
    assert spot(b) == ("Oma's", 51.1, 17.0)


def test_apply_beyond_a_thousand_photos_goes_in_rounds_and_ends(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    db.add_all(Photo(visible=True, **OLD_SPOT, place_name="Grandma's house") for _ in range(1001))
    db.add_all(Photo(visible=True, **OLD_SPOT, place_name="Oma's") for _ in range(5))
    db.commit()
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    editor.patch(f"{URL}/{place['id']}", json={"version": 1, "name": "Omas Haus"})
    url = f"{URL}/{place['id']}/apply"
    first, second, third = (editor.post(url, json={"old": OLD}).json() for _ in range(3))
    assert [(x["changed"], x["remaining"]) for x in (first, second, third)] == [
        (1000, 1),
        (1, 0),
        (0, 0),
    ]
    assert third["batch_id"] is None
    names = Counter(db.scalars(select(Photo.place_name)))
    assert names == {"Omas Haus": 1001, "Oma's": 5}
    for out in (second, first):
        assert editor.post(UNDO.format(out["batch_id"])).status_code == 200
    db.expire_all()
    assert Counter(db.scalars(select(Photo.place_name))) == {"Grandma's house": 1001, "Oma's": 5}


def test_apply_and_undo_respect_edits_made_meanwhile(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    a = photo_at(db, "Grandma's house")
    b = photo_at(db, "Grandma's house")
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    url = f"{URL}/{place['id']}"
    editor.patch(url, json={"version": 1, "name": "Omas Haus"})
    r = editor.patch(
        f"/api/v1/photos/{a.id}", json={"version": 1, "place": OLD | {"name": "Bei Oma"}}
    )
    assert r.status_code == 200
    r = editor.post(f"{url}/apply", json={"old": OLD})
    out = r.json()
    assert (out["changed"], out["remaining"]) == (1, 0)
    db.expire_all()
    assert (a.place_name, b.place_name) == ("Bei Oma", "Omas Haus")
    r = editor.patch(url, json={"version": 1, "name": "Again"})
    assert (r.status_code, r.json()["detail"]) == (409, "version_conflict")
    r = editor.patch(f"/api/v1/photos/{b.id}", json={"version": 2, "place": {"name": "Anders"}})
    assert r.status_code == 200
    r = editor.post(UNDO.format(out["batch_id"]))
    assert (r.status_code, r.json()["detail"]) == (409, "changed_since")
    db.expire_all()
    assert b.place_name == "Anders"


def test_apply_checks_the_place_and_the_role(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    editor = login_as("editor")
    place = editor.post(URL, json=BODY).json()
    url = f"{URL}/{place['id']}/apply"
    assert editor.post(f"{URL}/{uuid.uuid4()}/apply", json={"old": OLD}).status_code == 404
    assert editor.post(url, json={"old": OLD | {"latitude": 91}}).status_code == 422
    assert login_as("viewer").post(url, json={"old": OLD}).status_code == 403


def test_a_move_alone_keeps_the_typed_name(
    login_as: Callable[[str], TestClient], db: Session
) -> None:
    shouted = photo_at(db, "BRESLAU")
    editor = login_as("editor")
    place = editor.post(URL, json=BODY | {"name": "Breslau", "aliases": []}).json()
    url = f"{URL}/{place['id']}"
    editor.patch(url, json={"version": 1, "latitude": 51.2, "longitude": 17.1})
    r = editor.post(f"{url}/apply", json={"old": OLD | {"name": "Breslau"}})
    assert (r.status_code, r.json()["changed"]) == (200, 1)
    db.expire_all()
    assert spot(shouted) == ("BRESLAU", 51.2, 17.1)
