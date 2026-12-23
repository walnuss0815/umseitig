from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.modelhelpers import add_reader
from tests.suggesthelpers import (
    add_custom,
    add_reading,
    back_result,
    by_field,
    day,
    envelope_result,
    front_result,
    make_album,
    make_photo,
    origin_of,
    run,
    run_album,
    set_year,
    suggestions,
)
from tests.test_suggestions import auto_on, envelope, two_readers
from umseitig.ai.orientation_model import MODEL_REVISION
from umseitig.ai.origin import set_origin
from umseitig.ai.review import adds_coordinates_only
from umseitig.config import Settings
from umseitig.models import (
    Album,
    AppSetting,
    ChangeLog,
    Job,
    Photo,
    PhotoSide,
    Reading,
    Suggestion,
    User,
)

Login = Callable[[str], TestClient]


def accept(editor: TestClient, suggestion: Suggestion, version: int, **body: Any) -> Any:
    return editor.post(
        f"/api/v1/suggestions/{suggestion.id}/accept", json={"version": version} | body
    )


def photo_row(db: Session, photo: Photo) -> Photo:
    db.expire_all()
    return db.get_one(Photo, photo.id)


def user_id(db: Session) -> Any:
    return db.scalars(select(User.id)).first()


def rotation_suggestion(db: Session, s: Any, side: PhotoSide, value: int = 90) -> Suggestion:
    suggestion = Suggestion(
        photo_id=s.photo.id,
        side_id=side.id,
        field="rotation",
        value={"rotation": value},
        value_key=str(value),
        origin="model",
        reading_ids=[],
    )
    db.add(suggestion)
    db.commit()
    return suggestion


# --- list ------------------------------------------------------------------------------------


def test_list_shows_sources_and_candidates(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    settings.places_db = places_db
    s = make_photo(db, settings)
    reading = add_reading(db, s.back, back_result(names=("Opa",), places=("Neustadt",)))
    run(db, s.photo, places_db)
    editor = login_as("editor")
    response = editor.get("/api/v1/suggestions", params={"photo_id": str(s.photo.id)})
    assert response.status_code == 200
    body = {x["field"]: x for x in response.json()}
    assert sorted(body) == ["back_text", "date", "names", "place"]
    date_item = body["date"]
    assert date_item["state"] == "open" and date_item["origin"] == "model"
    assert date_item["photo_id"] == str(s.photo.id) and date_item["album_id"] is None
    assert date_item["side_id"] == str(s.back.id)
    assert date_item["target_version"] == s.photo.version
    assert date_item["value"]["text"] == "14.6.74"
    assert date_item["sources"] == [
        {"reading_id": str(reading.id), "reader_slot": "reader_1", "model": reading.model}
    ]
    assert len(body["place"]["candidates"]) == 4
    assert body["names"]["candidates"] is None


def test_list_filters(db: Session, settings: Settings, login_as: Login) -> None:
    album = make_album(db)
    one = make_photo(db, settings, album=album)
    two = make_photo(db, settings)
    add_reading(db, one.back, back_result(names=("Opa",)))
    add_reading(db, two.back, back_result(names=("Oma",)))
    run(db, one.photo)
    run(db, two.photo)
    (ignored,) = suggestions(db, two.photo, "names")
    ignored.state = "ignored"
    side = envelope(db, settings, album)
    add_reading(db, side, envelope_result())
    run_album(db, album)
    editor = login_as("editor")

    def ids(**params: Any) -> set[str]:
        response = editor.get("/api/v1/suggestions", params=params)
        assert response.status_code == 200
        return {x["id"] for x in response.json()}

    mine = {str(x.id) for x in suggestions(db, one.photo)}
    albums = {str(x.id) for x in suggestions(db, album)}
    assert ids(photo_id=str(one.photo.id)) == mine
    assert ids(album_id=str(album.id)) == mine | albums  # photos of the album and its own
    assert ids(photo_id=str(two.photo.id), state="ignored") == {str(ignored.id)}
    assert str(ignored.id) not in ids()  # open by default
    assert editor.get("/api/v1/suggestions", params={"state": "bogus"}).status_code == 422


def test_a_cut_list_keeps_the_suggestions_of_the_album_itself(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db)
    photos = [make_photo(db, settings, album=album) for _ in range(3)]
    for one in photos:
        add_reading(db, one.back, back_result(names=("Opa",)))
        run(db, one.photo)
    side = envelope(db, settings, album)  # read last, so its suggestions are the newest
    add_reading(db, side, envelope_result())
    run_album(db, album)
    mine = {str(x.id) for x in suggestions(db, album)}
    assert mine

    response = login_as("editor").get(
        "/api/v1/suggestions", params={"album_id": str(album.id), "limit": len(mine) + 1}
    )

    listed = response.json()
    assert mine <= {x["id"] for x in listed}
    assert len(listed) == len(mine) + 1


def test_list_hides_trashed_photos(db: Session, settings: Settings, login_as: Login) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    s.photo.deleted_at = s.photo.created_at
    db.commit()
    assert login_as("editor").get("/api/v1/suggestions").json() == []


def test_count_counts_what_the_review_shows(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db)
    shown = make_photo(db, settings, album=album)
    decided = make_photo(db, settings)
    trashed = make_photo(db, settings)
    hidden = make_photo(db, settings)  # visible while its suggestions are made
    for one in (shown, decided, trashed, hidden):
        add_reading(db, one.back, back_result(names=("Opa",)))
        run(db, one.photo)
    assert suggestions(db, hidden.photo)  # suggest_photo skips invisible photos: hide it after
    for s in suggestions(db, decided.photo):
        s.state = "ignored"
    trashed.photo.deleted_at = trashed.photo.created_at
    hidden.photo.visible = False
    side = envelope(db, settings, album)  # the album's own suggestions are not counted
    add_reading(db, side, envelope_result())
    run_album(db, album)
    db.commit()

    response = login_as("editor").get("/api/v1/suggestions/count")

    assert response.status_code == 200
    assert response.json() == {"open_count": 1}


# --- accept ----------------------------------------------------------------------------------


def test_accept_writes_the_field_and_the_origin(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result())
    run(db, s.photo)
    editor = login_as("editor")
    date_suggestion = by_field(db, s.photo)["date"]
    version = s.photo.version
    response = accept(editor, date_suggestion, version)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "accepted"
    assert response.json()["target_version"] == version + 1
    photo = photo_row(db, s.photo)
    assert photo.date_value == day("1974-06-14") and photo.date_text == "14.6.74"
    assert photo.version == version + 1
    origin = origin_of(db, photo, "date")
    assert origin is not None
    assert (origin.origin, origin.set_by, origin.suggestion_id) == (
        "accepted",
        user_id(db),
        date_suggestion.id,
    )
    (change,) = db.scalars(select(ChangeLog).where(ChangeLog.field == "date"))
    assert change.changed_by == user_id(db)
    assert change.new_value is not None and change.new_value["value"] == "1974-06-14T12:00:00"
    db.refresh(date_suggestion)
    assert date_suggestion.state == "accepted"
    assert date_suggestion.decided_by == user_id(db) and date_suggestion.decided_at is not None


def test_accept_bumps_the_photo_version_once(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    before = photo_row(db, s.photo).version
    accept(login_as("editor"), by_field(db, s.photo)["names"], before)
    assert photo_row(db, s.photo).version == before + 1
    assert photo_row(db, s.photo).back_names == "Opa"
    assert origin_of(db, s.photo, "back_names").origin == "accepted"  # type: ignore[union-attr]


def test_accept_with_a_stale_version_is_a_conflict(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    response = accept(login_as("editor"), by_field(db, s.photo)["names"], s.photo.version + 5)
    assert response.status_code == 409
    assert response.json()["detail"] == "version_conflict"
    assert response.json()["current"]["id"] == str(s.photo.id)
    assert photo_row(db, s.photo).back_names is None
    assert len(suggestions(db, s.photo, "names")) == 1
    assert origin_of(db, s.photo, "back_names") is None


def test_a_decided_suggestion_cannot_be_accepted_again(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    editor = login_as("editor")
    names = by_field(db, s.photo)["names"]
    assert accept(editor, names, s.photo.version).status_code == 200
    again = accept(editor, names, s.photo.version + 1)
    assert (again.status_code, again.json()["detail"]) == (409, "not_open")
    assert editor.post(f"/api/v1/suggestions/{names.id}/ignore").status_code == 409


def test_accept_unknown_and_trashed(db: Session, settings: Settings, login_as: Login) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    editor = login_as("editor")
    names = by_field(db, s.photo)["names"]
    s.photo.deleted_at = s.photo.created_at
    db.commit()
    assert accept(editor, names, s.photo.version).status_code == 404
    missing = editor.post(
        "/api/v1/suggestions/00000000-0000-0000-0000-000000000009/accept", json={"version": 1}
    )
    assert missing.status_code == 404


def test_accept_with_an_edited_text_is_manual(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    names = by_field(db, s.photo)["names"]
    response = accept(login_as("editor"), names, s.photo.version, value="Opa Hans")
    assert response.json()["state"] == "edited"
    assert photo_row(db, s.photo).back_names == "Opa Hans"
    assert origin_of(db, s.photo, "back_names").origin == "manual"  # type: ignore[union-attr]
    run(db, s.photo)  # the analysis does not touch it
    assert photo_row(db, s.photo).back_names == "Opa Hans"


def test_accept_with_the_same_text_is_not_an_edit(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    names = by_field(db, s.photo)["names"]
    response = accept(login_as("editor"), names, s.photo.version, value="Opa")
    assert response.json()["state"] == "accepted"


def test_accept_with_a_blank_text_is_refused(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    names = by_field(db, s.photo)["names"]
    assert accept(login_as("editor"), names, s.photo.version, value="  ").status_code == 422
    assert len(suggestions(db, s.photo, "names")) == 1


def test_accept_with_an_edited_date_parses_it(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 1, 1), date(1974, 12, 31))
    s = make_photo(db, settings, album=album)
    add_reading(db, s.back, back_result())
    run(db, s.photo)
    editor = login_as("editor")
    date_suggestion = by_field(db, s.photo)["date"]
    bad = accept(editor, date_suggestion, s.photo.version, value="31.2.74")
    assert (bad.status_code, bad.json()["detail"]) == (422, "invalid_date")
    assert len(suggestions(db, s.photo, "date")) == 1
    response = accept(editor, date_suggestion, s.photo.version, value="Sommer 74")
    assert response.json()["state"] == "edited"
    photo = photo_row(db, s.photo)
    assert (photo.date_value, photo.date_precision, photo.date_approximate) == (
        day("1974-06-01"),
        "season",
        True,
    )
    assert origin_of(db, photo, "date").origin == "manual"  # type: ignore[union-attr]


def test_accept_a_date_text_that_means_the_same_is_not_an_edit(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result())
    run(db, s.photo)
    date_suggestion = by_field(db, s.photo)["date"]
    response = accept(login_as("editor"), date_suggestion, s.photo.version, value="14.6.74")
    assert response.json()["state"] == "accepted"


def test_accept_a_clear_place(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo, places_db)
    place = by_field(db, s.photo)["place"]
    assert accept(login_as("editor"), place, s.photo.version).json()["state"] == "accepted"
    photo = photo_row(db, s.photo)
    assert (photo.place_name, photo.latitude, photo.longitude) == ("Breslau", 51.1, 17.03333)
    assert origin_of(db, photo, "place").origin == "accepted"  # type: ignore[union-attr]


def test_accept_picks_one_of_the_candidates(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Neustadt",)))
    run(db, s.photo, places_db)
    place = by_field(db, s.photo)["place"]
    chosen = place.value["candidates"][1]
    editor = login_as("editor")
    bad = accept(editor, place, s.photo.version, value={"place_id": -5})
    assert (bad.status_code, bad.json()["detail"]) == (422, "not_a_candidate")
    response = accept(editor, place, s.photo.version, value={"place_id": chosen["place_id"]})
    assert response.json()["state"] == "accepted"
    photo = photo_row(db, s.photo)
    assert (photo.place_name, photo.latitude, photo.longitude) == (
        "Neustadt",
        chosen["latitude"],
        chosen["longitude"],
    )
    assert origin_of(db, photo, "place").origin == "accepted"  # type: ignore[union-attr]
    other = make_photo(db, settings)
    add_reading(db, other.back, back_result(places=("Neustadt",)))
    run(db, other.photo, places_db)
    again = by_field(db, other.photo)["place"]
    value = {"source": "geonames", "place_id": chosen["place_id"]}
    assert accept(editor, again, other.photo.version, value=value).json()["state"] == "accepted"
    assert photo_row(db, other.photo).latitude == chosen["latitude"]
    third = make_photo(db, settings)
    add_reading(db, third.back, back_result(places=("Neustadt",)))
    run(db, third.photo, places_db)
    value = {"source": "custom", "place_id": chosen["place_id"]}
    bad = accept(editor, by_field(db, third.photo)["place"], third.photo.version, value=value)
    assert (bad.status_code, bad.json()["detail"]) == (422, "not_a_candidate")


def test_a_completion_of_a_typed_name_is_not_an_overwrite(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    s = make_photo(db, settings, place_name="Breslau")
    set_origin(db, s.photo.id, "place", "manual", None)  # a person typed it
    t = make_photo(db, settings, place_name="Neustadt")
    set_origin(db, t.photo.id, "place", "manual", None)
    db.commit()
    run(db, s.photo, places_db)
    run(db, t.photo, places_db)
    editor = login_as("editor")
    listed = editor.get("/api/v1/suggestions", params={"photo_id": str(s.photo.id)}).json()
    assert [(x["field"], x["origin"], x["over_confirmed"]) for x in listed] == [
        ("place", "lookup", False)
    ]
    editor.post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all", json={"version": s.photo.version}
    )
    assert (photo_row(db, s.photo).place_name, photo_row(db, s.photo).latitude) == ("Breslau", 51.1)
    # the candidates-only completion of "Neustadt" stays open after accept-all
    editor.post(
        f"/api/v1/photos/{t.photo.id}/suggestions/accept-all", json={"version": t.photo.version}
    )
    assert by_field(db, t.photo)["place"].state == "open"
    # coordinates typed after the completion was made are never overwritten by accept-all
    u = make_photo(db, settings, place_name="Breslau")
    set_origin(db, u.photo.id, "place", "manual", None)
    db.commit()
    run(db, u.photo, places_db)
    patched = editor.patch(
        f"/api/v1/photos/{u.photo.id}",
        json={
            "version": u.photo.version,
            "place": {"name": "Breslau", "latitude": 50.0, "longitude": 17.0},
        },
    ).json()
    listed = editor.get("/api/v1/suggestions", params={"photo_id": str(u.photo.id)}).json()
    assert [x for x in listed if x["field"] == "place"] == []
    editor.post(
        f"/api/v1/photos/{u.photo.id}/suggestions/accept-all", json={"version": patched["version"]}
    )
    assert photo_row(db, u.photo).latitude == 50.0


def test_typing_the_read_name_offers_its_completion(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo, places_db)
    assert by_field(db, s.photo)["place"].origin == "model"
    editor = login_as("editor")
    response = editor.patch(
        f"/api/v1/photos/{s.photo.id}",
        json={"version": s.photo.version, "place": {"name": "Breslau"}},
    )
    assert response.status_code == 200, response.text
    run(db, s.photo, places_db)
    found = by_field(db, s.photo)["place"]
    assert (found.origin, found.value["name"], found.value["latitude"]) == (
        "lookup",
        "Breslau",
        51.1,
    )


def test_a_completion_never_counts_once_the_photo_has_coordinates(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings, place_name="Breslau")
    run(db, s.photo, places_db)
    place = by_field(db, s.photo)["place"]
    photo = photo_row(db, s.photo)
    assert adds_coordinates_only(photo, place)
    photo.latitude, photo.longitude = 50.0, 17.0
    assert not adds_coordinates_only(photo, place)
    photo.latitude, photo.longitude, photo.place_name = None, None, "Neustadt"
    assert not adds_coordinates_only(photo, place)


def accept_all(editor: TestClient, photo: Photo, version: int) -> Any:
    return editor.post(
        f"/api/v1/photos/{photo.id}/suggestions/accept-all", json={"version": version}
    )


def test_the_list_tells_what_accept_all_takes(
    db: Session, settings: Settings, login_as: Login
) -> None:
    def place(**fields: Any) -> Suggestion:
        value = {"name": "Oma's", "latitude": 51.1, "longitude": 17.0, "source": "custom"}
        return Suggestion(
            field="place",
            value={**value, **fields.pop("value", {})},
            value_key=fields.pop("value_key", "id:1"),
            origin=fields.pop("origin", "model"),
            reading_ids=[],
            **fields,
        )

    album = make_album(db, place_name="Oma's")
    member = make_photo(db, settings, album=album, place_name="Oma's")
    set_origin(db, member.photo.id, "place", "auto", None)
    only_candidates = {"latitude": None, "longitude": None, "candidates": [{"place_id": 1}]}
    db.add_all(
        [
            place(album_id=album.id, value_key="synonym:oma's:custom:x"),
            place(
                album_id=album.id, value_key="lookup:name:x", origin="lookup", value=only_candidates
            ),
            place(album_id=album.id, value_key="id:2"),
            place(photo_id=member.photo.id, value_key="synonym:oma's:custom:x"),
            place(photo_id=member.photo.id, value_key="id:3"),
        ]
    )
    db.commit()
    params = {"album_id": str(album.id)}
    listed = login_as("editor").get("/api/v1/suggestions", params=params).json()
    flags = [
        (x["album_id"] is not None, x["value"]["latitude"] is None, x["in_accept_all"])
        for x in listed
    ]
    assert sorted(flags) == [
        (False, False, False),  # the photo's AI place match
        (False, False, True),
        (True, False, False),  # the album's AI place match
        (True, False, True),
        (True, True, False),  # candidates only: "Which place?"
    ]
    assert sum(x["ai_match"] for x in listed) == 2  # the two AI place matches


def test_accept_all_leaves_an_ai_place_match_but_takes_a_lookup(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    # the AI's reading of a saved name never goes in with Accept all, whoever set the name
    ai = make_photo(db, settings, place_name="Oma's")
    set_origin(db, ai.photo.id, "place", "auto", None)
    db.add(
        Suggestion(
            photo_id=ai.photo.id,
            field="place",
            value={"name": "Oma's", "latitude": 51.1, "longitude": 17.0, "source": "custom"},
            value_key="synonym:oma's:custom:x",
            origin="model",
            reading_ids=[],
        )
    )
    db.commit()
    editor = login_as("editor")
    response = accept_all(editor, ai.photo, ai.photo.version)
    assert response.status_code == 200 and response.json()["latitude"] is None
    assert [x.field for x in suggestions(db, ai.photo)] == ["place"]  # still open

    # a lookup completion only adds coordinates to the saved name, so it does
    lookup = make_photo(db, settings, place_name="Breslau")
    set_origin(db, lookup.photo.id, "place", "manual", None)
    db.commit()
    run(db, lookup.photo, places_db)
    assert by_field(db, lookup.photo)["place"].origin == "lookup"
    assert accept_all(editor, lookup.photo, lookup.photo.version).json()["latitude"] == 51.1
    assert suggestions(db, lookup.photo, "place") == []


def test_accept_all_leaves_the_readers_which_place_open(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    db.add(
        Suggestion(
            photo_id=s.photo.id,
            field="place",
            value={"name": "Neustadt", "latitude": None, "longitude": None, "candidates": [{}]},
            value_key="name:neustadt",
            origin="model",
            reading_ids=[],
        )
    )
    db.commit()
    response = accept_all(login_as("editor"), s.photo, s.photo.version)
    assert response.status_code == 200 and response.json()["place_name"] is None
    assert [x.field for x in suggestions(db, s.photo)] == ["place"]  # still open


def test_accept_an_unclear_place_without_a_choice_writes_the_name(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Neustadt",)))
    run(db, s.photo, places_db)
    place = by_field(db, s.photo)["place"]
    accept(login_as("editor"), place, s.photo.version)
    photo = photo_row(db, s.photo)
    assert (photo.place_name, photo.latitude, photo.longitude) == ("Neustadt", None, None)


def test_accept_an_edited_place_is_manual(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo, places_db)
    place = by_field(db, s.photo)["place"]
    editor = login_as("editor")
    half = accept(editor, place, s.photo.version, value={"name": "x", "latitude": 5})
    assert half.status_code == 422
    response = accept(editor, place, s.photo.version, value={"name": "Mein Ort"})
    assert response.json()["state"] == "edited"
    photo = photo_row(db, s.photo)
    assert (photo.place_name, photo.latitude) == ("Mein Ort", None)
    assert origin_of(db, photo, "place").origin == "manual"  # type: ignore[union-attr]


# --- ignore ----------------------------------------------------------------------------------


def test_ignore_keeps_the_value_out(db: Session, settings: Settings, login_as: Login) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    names = by_field(db, s.photo)["names"]
    version = photo_row(db, s.photo).version
    response = login_as("editor").post(f"/api/v1/suggestions/{names.id}/ignore")
    assert response.status_code == 200 and response.json()["state"] == "ignored"
    db.refresh(names)
    assert names.state == "ignored" and names.decided_by == user_id(db)
    photo = photo_row(db, s.photo)
    assert (photo.back_names, photo.version) == (None, version)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    assert suggestions(db, s.photo, "names") == []


def test_ignore_unknown(login_as: Login) -> None:
    response = login_as("editor").post(
        "/api/v1/suggestions/00000000-0000-0000-0000-000000000009/ignore"
    )
    assert response.status_code == 404


# --- accept all ------------------------------------------------------------------------------


def test_accept_all_applies_every_open_suggestion_once(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    add_reading(db, s.front, front_result("Zwei Kinder"))
    run(db, s.photo)
    rotation = rotation_suggestion(db, s, s.front, 90)
    version = photo_row(db, s.photo).version
    response = login_as("editor").post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all", json={"version": version}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == version + 1
    assert (body["caption"], body["back_names"], body["back_text"]) == (
        "Zwei Kinder",
        "Opa",
        "Opa im Garten\n14.6.74",
    )
    assert body["date_text"] == "14.6.74"
    assert body["front"]["rotation"] == 90
    assert suggestions(db, s.photo) == []
    db.refresh(rotation)
    assert rotation.state == "accepted"
    for field in ("caption", "back_names", "back_text", "date", "front.rotation"):
        found = origin_of(db, s.photo, field)
        assert found is not None and found.origin == "accepted", field


def test_accept_all_with_a_stale_version_changes_nothing(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    response = login_as("editor").post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all", json={"version": 99}
    )
    assert response.status_code == 409 and response.json()["detail"] == "version_conflict"
    assert len(suggestions(db, s.photo)) == 3
    assert photo_row(db, s.photo).back_names is None


def test_accept_all_without_suggestions_keeps_the_version(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    response = login_as("editor").post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all", json={"version": s.photo.version}
    )
    assert response.status_code == 200 and response.json()["version"] == s.photo.version


# --- rotation --------------------------------------------------------------------------------


def test_accepting_a_rotation_turns_the_side_and_reads_again(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    suggestion = rotation_suggestion(db, s, s.back, 270)
    version, edit = s.photo.version, s.back.edit_version
    response = accept(login_as("editor"), suggestion, version)
    assert response.status_code == 200 and response.json()["state"] == "accepted"
    db.expire_all()
    back = db.get_one(PhotoSide, s.back.id)
    assert (back.rotation, back.edit_version) == (270, edit + 1)
    assert db.get_one(Photo, s.photo.id).version == version + 1
    origin = origin_of(db, s.photo, "back.rotation")
    assert origin is not None and (origin.origin, origin.suggestion_id) == (
        "accepted",
        suggestion.id,
    )
    # the new edit version is rendered, and the render queues the readings and the rotation check
    (render,) = db.scalars(select(Job).where(Job.type == "previews.render"))
    assert render.payload["edit_version"] == edit + 1 and render.payload["rotation"] == 270
    (change,) = db.scalars(select(ChangeLog).where(ChangeLog.field == "back.rotation"))
    assert (change.old_value, change.new_value) == (0, 270)


def test_an_edited_rotation_is_manual(db: Session, settings: Settings, login_as: Login) -> None:
    s = make_photo(db, settings)
    suggestion = rotation_suggestion(db, s, s.front, 90)
    editor = login_as("editor")
    assert accept(editor, suggestion, s.photo.version, value=45).status_code == 422
    response = accept(editor, suggestion, s.photo.version, value=180)
    assert response.json()["state"] == "edited"
    db.expire_all()
    assert db.get_one(PhotoSide, s.front.id).rotation == 180
    assert origin_of(db, s.photo, "front.rotation").origin == "manual"  # type: ignore[union-attr]


def test_a_manual_rotation_retires_the_open_suggestion_of_that_side(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    front = rotation_suggestion(db, s, s.front, 90)
    back = rotation_suggestion(db, s, s.back, 180)
    editor = login_as("editor")
    response = editor.patch(
        f"/api/v1/sides/{s.front.id}", json={"rotation": 270, "version": s.photo.version}
    )
    assert response.status_code == 200
    db.refresh(front)
    db.refresh(back)
    assert (front.state, back.state) == ("ignored", "open")
    assert front.decided_by == user_id(db)


def test_a_bulk_rotation_retires_the_open_suggestion(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    front = rotation_suggestion(db, s, s.front, 90)
    response = login_as("editor").post(
        "/api/v1/photos/bulk",
        json={
            "items": [{"photo_id": str(s.photo.id), "version": s.photo.version}],
            "set": {"rotation_delta": 90},
        },
    )
    assert response.status_code == 200
    db.refresh(front)
    assert front.state == "ignored" and front.decided_by == user_id(db)


# --- album suggestions -----------------------------------------------------------------------


def album_suggestions(
    db: Session, settings: Settings, places_db: Path, **fields: Any
) -> tuple[Album, dict[str, Suggestion]]:
    album = make_album(db)
    side = envelope(db, settings, album)
    add_reading(db, side, envelope_result("Sommer 1974", ("Breslau",), "Bilder von Opa"))
    run_album(db, album, places_db)
    return album, by_field(db, album)


def test_accept_album_suggestions(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    album, found = album_suggestions(db, settings, places_db)
    editor = login_as("editor")
    version = album.version
    for field in ("period", "place", "notes"):
        response = accept(editor, found[field], version)
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "accepted"
        version += 1
        assert response.json()["target_version"] == version
    db.expire_all()
    album = db.get_one(Album, album.id)
    assert (album.period_text, album.period_start, album.period_end) == (
        "Sommer 1974",
        date(1974, 6, 1),
        date(1974, 8, 31),
    )
    assert (album.place_name, album.latitude, album.longitude) == ("Breslau", 51.1, 17.03333)
    assert album.notes == "Bilder von Opa"
    assert album.version == version


def test_accepting_a_custom_place_on_an_album_leaves_place_id_empty(
    db: Session, settings: Settings, login_as: Login
) -> None:
    custom = add_custom(db, "Grandma's house", aliases=("Oma's",), lat=51.1, lon=17.0)
    album = make_album(db, place_name="Oma's")
    run_album(db, album)
    place = by_field(db, album)["place"]
    assert place.value["source"] == "custom"
    value = {"source": "custom", "place_id": str(custom.id)}
    response = accept(login_as("editor"), place, album.version, value=value)
    assert response.json()["state"] == "accepted", response.text
    db.expire_all()
    album = db.get_one(Album, album.id)
    assert (album.place_name, album.latitude, album.longitude, album.place_id) == (
        "Oma's",
        51.1,
        17.0,
        None,
    )


def test_accept_an_edited_album_period(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    album, found = album_suggestions(db, settings, places_db)
    editor = login_as("editor")
    bad = accept(editor, found["period"], album.version, value="31.2.74")
    assert (bad.status_code, bad.json()["detail"]) == (422, "invalid_date")
    response = accept(editor, found["period"], album.version, value="1975")
    assert response.json()["state"] == "edited"
    db.expire_all()
    assert db.get_one(Album, album.id).period_start == date(1975, 1, 1)


def test_accept_an_album_suggestion_with_a_stale_version(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    album, found = album_suggestions(db, settings, places_db)
    response = accept(login_as("editor"), found["notes"], album.version + 3)
    assert response.status_code == 409
    assert response.json()["detail"] == "version_conflict"
    assert response.json()["current"]["id"] == str(album.id)
    db.expire_all()
    assert db.get_one(Album, album.id).notes is None


def test_ignore_an_album_suggestion(
    db: Session, settings: Settings, login_as: Login, places_db: Path
) -> None:
    album, found = album_suggestions(db, settings, places_db)
    editor = login_as("editor")
    assert editor.post(f"/api/v1/suggestions/{found['notes'].id}/ignore").status_code == 200
    run_album(db, album, places_db)
    assert "notes" not in by_field(db, album)


# --- the album period ------------------------------------------------------------------------


def apply_period(editor: TestClient, album: Album, **body: Any) -> Any:
    return editor.post(f"/api/v1/albums/{album.id}/period/apply", json=body)


def test_the_album_period_dates_the_undated_photos(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 6, 1), date(1974, 8, 31), period_text="Sommer 1974")
    undated = make_photo(db, settings, album=album)
    typed = make_photo(db, settings, album=album, date_text="13.5.")
    dated = make_photo(db, settings, album=album)
    dated.photo.date_value, dated.photo.date_precision = day("1970-01-01"), "year"
    hidden = make_photo(db, settings, album=album, visible=False)
    outside = make_photo(db, settings)
    db.commit()
    versions = {x.photo.id: x.photo.version for x in (undated, typed, dated, hidden, outside)}
    response = apply_period(login_as("editor"), album, version=album.version)
    assert response.status_code == 200, response.text
    assert response.json()["changed"] == 1
    db.expire_all()
    photo = db.get_one(Photo, undated.photo.id)
    assert photo.date_value == day("1974-06-01")
    assert (photo.date_precision, photo.date_approximate, photo.date_text) == (
        "season",
        True,
        "Sommer 1974",
    )
    assert photo.version == versions[photo.id] + 1
    origin = origin_of(db, photo, "date")
    assert origin is not None and origin.origin == "accepted" and origin.set_by == user_id(db)
    # the period suggestion of the photo was accepted
    (accepted,) = suggestions(db, photo, "date", state="accepted")
    assert (accepted.origin, accepted.decided_by) == ("album_period", user_id(db))
    assert origin.suggestion_id == accepted.id
    (change,) = db.scalars(select(ChangeLog).where(ChangeLog.photo_id == photo.id))
    assert str(change.batch_id) == response.json()["batch_id"]
    for untouched in (typed, dated, hidden, outside):
        row = db.get_one(Photo, untouched.photo.id)
        assert row.version == versions[row.id]
    assert db.get_one(Photo, typed.photo.id).date_value is None
    assert db.get_one(Photo, dated.photo.id).date_text is None


def test_the_period_apply_can_be_undone_as_a_batch(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 1, 1), date(1974, 12, 31))
    s = make_photo(db, settings, album=album)
    editor = login_as("editor")
    batch = apply_period(editor, album, version=album.version).json()["batch_id"]
    assert editor.post(f"/api/v1/changes/{batch}/undo").status_code == 200
    assert photo_row(db, s.photo).date_value is None


def test_the_period_apply_needs_a_period(db: Session, settings: Settings, login_as: Login) -> None:
    album = make_album(db)
    response = apply_period(login_as("editor"), album, version=album.version)
    assert (response.status_code, response.json()["detail"]) == (422, "no_period")


def test_the_period_apply_checks_the_album_version(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 1, 1), date(1974, 12, 31))
    s = make_photo(db, settings, album=album)
    editor = login_as("editor")
    response = apply_period(editor, album, version=album.version + 1)
    assert response.status_code == 409 and response.json()["detail"] == "version_conflict"
    assert photo_row(db, s.photo).date_value is None
    assert apply_period(editor, album, version=album.version).status_code == 200


def test_the_period_apply_needs_the_album_version(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 1, 1), date(1974, 12, 31))
    assert apply_period(login_as("editor"), album).status_code == 422


def test_the_period_apply_of_an_unknown_album(login_as: Login) -> None:
    response = login_as("editor").post(
        "/api/v1/albums/00000000-0000-0000-0000-000000000009/period/apply", json={"version": 1}
    )
    assert response.status_code == 404


def test_the_period_apply_leaves_photos_with_another_decision(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 6, 1), date(1974, 8, 31), period_text="Sommer 1974")
    read = make_photo(db, settings, album=album)  # a reading gave a date: a person reviews it
    add_reading(db, read.back, back_result(date="14.6.74"))
    run(db, read.photo)
    ignored = make_photo(db, settings, album=album)
    run(db, ignored.photo)
    (period,) = suggestions(db, ignored.photo, "date")
    period.state = "ignored"
    db.commit()
    plain = make_photo(db, settings, album=album)
    response = apply_period(login_as("editor"), album, version=album.version)
    assert response.json()["changed"] == 1
    assert photo_row(db, plain.photo).date_value is not None
    assert photo_row(db, read.photo).date_value is None
    assert photo_row(db, ignored.photo).date_value is None
    assert len(suggestions(db, read.photo, "date")) == 1  # still open


# --- undo of auto-saved dates ----------------------------------------------------------------


def auto_saved_photo(db: Session, settings: Settings, album: Album | None = None) -> Any:
    auto_on(db)
    s = make_photo(db, settings, album=album)
    two_readers(db, s)
    run(db, s.photo)
    assert photo_row(db, s.photo).date_value is not None
    return s


def test_undo_one_auto_saved_date(db: Session, settings: Settings, login_as: Login) -> None:
    one = auto_saved_photo(db, settings)
    two = auto_saved_photo(db, settings)
    after_auto = photo_row(db, one.photo).version
    response = login_as("editor").post(
        "/api/v1/ai/auto/undo", json={"photo_ids": [str(one.photo.id)]}
    )
    assert response.status_code == 200 and response.json() == {"undone": 1}
    db.expire_all()
    first = db.get_one(Photo, one.photo.id)
    assert (first.date_value, first.date_precision, first.date_text) == (None, None, None)
    assert first.version == after_auto + 1
    assert origin_of(db, first, "date") is None
    # the suggestion is open again: a person can accept it after all
    (reopened,) = suggestions(db, first, "date")
    assert reopened.value["value"] == "1974-06-14T12:00:00"
    assert db.get_one(Photo, two.photo.id).date_value is not None
    assert origin_of(db, two.photo, "date").origin == "auto"  # type: ignore[union-attr]
    changes = list(
        db.scalars(
            select(ChangeLog)
            .where(ChangeLog.photo_id == first.id, ChangeLog.field == "date")
            .order_by(ChangeLog.changed_at, ChangeLog.id)
        )
    )
    assert [c.changed_by for c in changes] == [None, user_id(db)]
    # a person wrote the date last, so it is not saved again, and the suggestion stays
    run(db, first)
    assert photo_row(db, first).date_value is None
    assert [x.id for x in suggestions(db, first, "date")] == [reopened.id]


def test_undo_the_auto_saved_dates_of_an_album(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db)
    one = auto_saved_photo(db, settings, album)
    two = auto_saved_photo(db, settings, album)
    other = auto_saved_photo(db, settings)
    response = login_as("editor").post("/api/v1/ai/auto/undo", json={"album_id": str(album.id)})
    assert response.json() == {"undone": 2}
    assert photo_row(db, one.photo).date_value is None
    assert photo_row(db, two.photo).date_value is None
    assert photo_row(db, other.photo).date_value is not None


def test_undo_leaves_a_date_a_person_changed(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = auto_saved_photo(db, settings)
    editor = login_as("editor")
    assert (
        editor.patch(
            f"/api/v1/photos/{s.photo.id}",
            json={"version": photo_row(db, s.photo).version, "date_text": "1980"},
        ).status_code
        == 200
    )
    response = editor.post("/api/v1/ai/auto/undo", json={"photo_ids": [str(s.photo.id)]})
    assert response.json() == {"undone": 0}
    assert photo_row(db, s.photo).date_text == "1980"


def test_undo_needs_exactly_one_target(login_as: Login) -> None:
    editor = login_as("editor")
    assert editor.post("/api/v1/ai/auto/undo", json={}).status_code == 422
    both = {"photo_ids": [], "album_id": "00000000-0000-0000-0000-000000000009"}
    assert editor.post("/api/v1/ai/auto/undo", json=both).status_code == 422
    unknown = {"album_id": "00000000-0000-0000-0000-000000000009"}
    assert editor.post("/api/v1/ai/auto/undo", json=unknown).status_code == 404


# --- filter and progress ---------------------------------------------------------------------


def test_the_grid_filters_by_open_suggestions(
    db: Session, settings: Settings, login_as: Login
) -> None:
    with_open = make_photo(db, settings)
    decided = make_photo(db, settings)
    plain = make_photo(db, settings)
    for s in (with_open, decided):
        add_reading(db, s.back, back_result(names=("Opa",)))
        run(db, s.photo)
    for suggestion in suggestions(db, decided.photo):
        suggestion.state = "ignored"
    db.commit()
    editor = login_as("editor")

    def listed(**params: Any) -> set[str]:
        response = editor.get("/api/v1/photos", params=params)
        assert response.status_code == 200
        return {i["id"] for i in response.json()["items"]}

    assert listed(open_suggestions="true") == {str(with_open.photo.id)}
    assert listed() == {str(x.photo.id) for x in (with_open, decided, plain)}


def test_album_progress_counts_reviewed_photos(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db)
    waiting = make_photo(db, settings, album=album)  # an open suggestion
    done = make_photo(db, settings, album=album)  # read, nothing open
    make_photo(db, settings, album=album)  # nothing read
    only_rotation = make_photo(db, settings, album=album)  # only the rotation check ran
    add_reading(db, waiting.back, back_result(names=("Opa",)))
    add_reading(db, done.back, back_result(names=("Opa",)))
    add_reading(db, only_rotation.front, {"rotation": 0, "confidence": 0.9}, task="orientation")
    run(db, waiting.photo)
    run(db, done.photo)
    for suggestion in suggestions(db, done.photo):
        suggestion.state = "accepted"
    db.commit()
    editor = login_as("editor")
    (item,) = (a for a in editor.get("/api/v1/albums").json() if a["id"] == str(album.id))
    assert (item["photo_count"], item["reviewed_count"]) == (4, 1)
    detail = editor.get(f"/api/v1/albums/{album.id}").json()
    assert detail["reviewed_count"] == 1


# --- analyse again ---------------------------------------------------------------------------


def orientation_jobs(db: Session) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type == "orientation.detect")))


def test_analyse_runs_the_rotation_check_again(
    db: Session, settings: Settings, login_as: Login, tmp_path: Path
) -> None:
    model = tmp_path / "orientation.onnx"
    model.write_bytes(b"x")
    settings.orientation_model = model
    s = make_photo(db, settings)
    db.add(
        Reading(
            side_id=s.front.id,
            task="orientation",
            model="m",
            model_version=MODEL_REVISION,
            prompt_version="p",
            edit_version=s.front.edit_version,
            result={"rotation": 0, "confidence": 0.9},
        )
    )
    db.commit()
    editor = login_as("editor")
    response = editor.post("/api/v1/ai/analyse", json={"photo_ids": [str(s.photo.id)]})
    assert response.status_code == 200
    # the front has a reading of this model already and is checked again; so is the back
    assert sorted(j.payload["side_id"] for j in orientation_jobs(db)) == sorted(
        [str(s.front.id), str(s.back.id)]
    )
    editor.post("/api/v1/ai/analyse", json={"photo_ids": [str(s.photo.id)]})
    assert len(orientation_jobs(db)) == 2  # still queued: the same jobs


def test_analyse_leaves_a_confirmed_rotation_alone(
    db: Session, settings: Settings, login_as: Login, tmp_path: Path
) -> None:
    model = tmp_path / "orientation.onnx"
    model.write_bytes(b"x")
    settings.orientation_model = model
    s = make_photo(db, settings)
    set_origin(db, s.photo.id, "front.rotation", "manual", None)
    db.commit()
    login_as("editor").post("/api/v1/ai/analyse", json={"all": True})
    assert [j.payload["side_id"] for j in orientation_jobs(db)] == [str(s.back.id)]


def test_a_new_reading_never_changes_what_a_person_confirmed(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    editor = login_as("editor")
    accept(editor, by_field(db, s.photo)["names"], photo_row(db, s.photo).version, value="Opa Hans")
    accept(editor, by_field(db, s.photo)["back_text"], photo_row(db, s.photo).version)
    before = photo_row(db, s.photo)
    snapshot = (before.back_names, before.back_text, before.version)
    add_reading(db, s.back, back_result("Ganz anderer Text", "1.1.1999", ("Fritz",), ()))
    add_reader(db)
    run(db, s.photo)
    after = photo_row(db, s.photo)
    assert (after.back_names, after.back_text, after.version) == snapshot
    # but the date was not decided by anybody, so the new reading is suggested
    assert by_field(db, s.photo)["date"].value["value"] == "1999-01-01T12:00:00"


# --- settings --------------------------------------------------------------------------------


def test_the_ai_settings(db: Session, login_as: Login) -> None:
    admin = login_as("admin")
    assert admin.get("/api/v1/ai/settings").json() == {
        "auto_save_dates": False,
        "image_long_edge": 2048,
    }
    response = admin.put("/api/v1/ai/settings", json={"auto_save_dates": True})
    assert response.json() == {"auto_save_dates": True, "image_long_edge": 2048}
    response = admin.put("/api/v1/ai/settings", json={"image_long_edge": 1600})
    assert response.json() == {"auto_save_dates": True, "image_long_edge": 1600}
    assert db.get_one(AppSetting, "ai.auto_save_dates", populate_existing=True).value is True
    assert admin.put("/api/v1/ai/settings", json={"image_long_edge": 10}).status_code == 422
    assert admin.put("/api/v1/ai/settings", json={"auto_save_dates": "yes"}).status_code == 422
    admin.put("/api/v1/ai/settings", json={"auto_save_dates": False})
    assert admin.get("/api/v1/ai/settings").json()["auto_save_dates"] is False


# --- a person's write, confirmed values ------------------------------------------------------


def test_a_patch_retires_the_suggestion_so_accept_all_leaves_the_value(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    editor = login_as("editor")
    patched = editor.patch(
        f"/api/v1/photos/{s.photo.id}",
        json={"version": s.photo.version, "back_names": "Opa Hans"},
    )
    assert patched.status_code == 200
    response = editor.post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all",
        json={"version": patched.json()["version"]},
    )
    assert response.status_code == 200
    assert response.json()["back_names"] == "Opa Hans"
    assert response.json()["origins"]["back_names"] == "manual"
    assert response.json()["back_text"] == "Opa im Garten\n14.6.74"


def confirmed_caption(db: Session, settings: Settings, origin: str = "manual") -> Any:
    s = make_photo(db, settings, caption="Mein Titel")
    set_origin(db, s.photo.id, "caption", origin, None)
    db.commit()
    add_reading(db, s.front, front_result("Etwas anderes"))
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    return s


def test_a_suggestion_over_a_confirmed_value_is_flagged(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = confirmed_caption(db, settings)
    body = login_as("editor").get("/api/v1/suggestions", params={"photo_id": str(s.photo.id)})
    flags = {x["field"]: x["over_confirmed"] for x in body.json()}
    assert flags == {"caption": True, "names": False, "back_text": False, "date": False}


def test_a_suggestion_over_a_value_without_an_origin_is_flagged(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings, caption="von früher")
    add_reading(db, s.front, front_result("Neu"))
    run(db, s.photo)
    (item,) = login_as("editor").get("/api/v1/suggestions").json()
    assert item["over_confirmed"] is True


def test_an_auto_value_is_not_confirmed(db: Session, settings: Settings, login_as: Login) -> None:
    s = confirmed_caption(db, settings, "auto")
    items = login_as("editor").get("/api/v1/suggestions", params={"photo_id": str(s.photo.id)})
    assert not any(x["over_confirmed"] for x in items.json())


def test_accept_all_skips_a_suggestion_over_a_confirmed_value(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = confirmed_caption(db, settings, "accepted")
    version = photo_row(db, s.photo).version
    response = login_as("editor").post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all", json={"version": version}
    )
    body = response.json()
    assert (body["caption"], body["back_names"]) == ("Mein Titel", "Opa")
    assert [x.field for x in suggestions(db, s.photo)] == ["caption"]  # still open


def test_one_explicit_accept_may_overwrite_a_confirmed_value(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = confirmed_caption(db, settings, "manual")
    (caption,) = suggestions(db, s.photo, "caption")
    response = accept(login_as("editor"), caption, photo_row(db, s.photo).version)
    assert response.status_code == 200 and response.json()["state"] == "accepted"
    photo = photo_row(db, s.photo)
    assert photo.caption == "Etwas anderes"
    origin = origin_of(db, photo, "caption")
    assert origin is not None and origin.origin == "accepted" and origin.set_by == user_id(db)
    (change,) = db.scalars(select(ChangeLog).where(ChangeLog.field == "caption"))
    assert (change.old_value, change.changed_by) == ("Mein Titel", user_id(db))


def test_a_period_apply_never_touches_a_confirmed_date(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 1, 1), date(1974, 12, 31))
    s = make_photo(db, settings, album=album)
    set_year(s.photo)
    set_origin(db, s.photo.id, "date", "manual", None)
    db.commit()
    response = apply_period(login_as("editor"), album, version=album.version)
    assert response.json()["changed"] == 0
    assert photo_row(db, s.photo).date_text == "1970"


# --- origins and the auto filter -------------------------------------------------------------


def test_the_photo_tells_where_each_field_comes_from(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = auto_saved_photo(db, settings)
    set_origin(db, s.photo.id, "caption", "accepted", None)
    set_origin(db, s.photo.id, "front.rotation", "manual", None)
    db.commit()
    editor = login_as("editor")
    body = editor.get(f"/api/v1/photos/{s.photo.id}").json()
    assert body["origins"] == {"date": "auto", "caption": "accepted", "front.rotation": "manual"}
    plain = make_photo(db, settings)
    assert editor.get(f"/api/v1/photos/{plain.photo.id}").json()["origins"] == {}


def test_the_grid_filters_by_auto_saved_dates(
    db: Session, settings: Settings, login_as: Login
) -> None:
    auto = auto_saved_photo(db, settings)
    other = make_photo(db, settings)
    set_year(other.photo)
    set_origin(db, other.photo.id, "date", "manual", None)
    db.commit()
    editor = login_as("editor")

    def listed(**params: Any) -> set[str]:
        return {i["id"] for i in editor.get("/api/v1/photos", params=params).json()["items"]}

    assert listed(auto_dates="true") == {str(auto.photo.id)}
    assert listed() == {str(auto.photo.id), str(other.photo.id)}
    flags = {i["id"]: i["auto_date"] for i in editor.get("/api/v1/photos").json()["items"]}
    assert flags == {str(auto.photo.id): True, str(other.photo.id): False}


# --- rotations of a side that is gone --------------------------------------------------------


def test_a_rotation_of_a_discarded_side_cannot_be_accepted(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    suggestion = rotation_suggestion(db, s, s.back, 90)
    s.back.discarded_at = s.photo.created_at
    db.commit()
    response = accept(login_as("editor"), suggestion, s.photo.version)
    assert (response.status_code, response.json()["detail"]) == (409, "not_open")


def test_accept_all_retires_a_rotation_it_cannot_apply(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    gone = rotation_suggestion(db, s, s.back, 90)
    s.back.discarded_at = s.photo.created_at
    db.commit()
    response = login_as("editor").post(
        f"/api/v1/photos/{s.photo.id}/suggestions/accept-all",
        json={"version": photo_row(db, s.photo).version},
    )
    assert response.status_code == 200 and response.json()["back_names"] == "Opa"
    db.refresh(gone)
    assert gone.state == "replaced"


# --- progress and the album period ------------------------------------------------------------


def test_a_reading_without_a_result_is_not_a_review(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db)
    failed = make_photo(db, settings, album=album)
    add_reading(db, failed.back, None, error="timeout")
    good = make_photo(db, settings, album=album)
    add_reading(db, good.back, back_result(text="", date=None))
    run(db, good.photo)
    (item,) = (
        a for a in login_as("editor").get("/api/v1/albums").json() if a["id"] == str(album.id)
    )
    assert item["reviewed_count"] == 1


def test_a_new_album_period_queues_the_suggestions_of_its_photos(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db)
    s = make_photo(db, settings, album=album)
    editor = login_as("editor")
    response = editor.patch(
        f"/api/v1/albums/{album.id}", json={"period_text": "Sommer 1974", "version": album.version}
    )
    assert response.status_code == 200
    db.expire_all()
    (job,) = db.scalars(select(Job).where(Job.type == "suggest.photo"))
    assert job.payload == {"photo_id": str(s.photo.id)}
    # a rename is no new period
    editor.patch(
        f"/api/v1/albums/{album.id}", json={"name": "Neu", "version": response.json()["version"]}
    )
    assert len(list(db.scalars(select(Job).where(Job.type == "suggest.photo")))) == 1


def test_an_undo_retires_other_open_date_suggestions_without_deciding(
    db: Session, settings: Settings, login_as: Login
) -> None:
    s = auto_saved_photo(db, settings)
    two_readers(db, s, back_result(date="14.6.75"), back_result(date="14.6.75"))
    run(db, s.photo)
    (newer,) = suggestions(db, s.photo, "date")
    login_as("editor").post("/api/v1/ai/auto/undo", json={"photo_ids": [str(s.photo.id)]})
    db.refresh(newer)
    assert (newer.state, newer.decided_by) == ("replaced", None)
    (reopened,) = suggestions(db, s.photo, "date")
    assert reopened.value["value"] == "1974-06-14T12:00:00"


# --- albums: photos that join or leave -------------------------------------------------------


def photo_jobs(db: Session) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type == "suggest.photo").order_by(Job.created_at)))


def test_photos_joining_an_album_queue_their_suggestions(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 6, 1), date(1974, 8, 31), period_text="Sommer 1974")
    one, two = make_photo(db, settings), make_photo(db, settings)
    editor = login_as("editor")
    ids = [str(one.photo.id), str(two.photo.id)]
    assert (
        editor.post(f"/api/v1/albums/{album.id}/photos", json={"photo_ids": ids}).status_code == 200
    )
    jobs = photo_jobs(db)
    assert sorted(j.payload["photo_id"] for j in jobs) == sorted(ids)
    assert all(
        j.dedupe_key == f"suggest:period:{j.payload['photo_id']}:{album.version}" for j in jobs
    )
    editor.post(f"/api/v1/albums/{album.id}/photos", json={"photo_ids": ids})  # no change
    assert len(photo_jobs(db)) == 2
    # the job gives them the period as a date suggestion
    run(db, one.photo)
    assert suggestions(db, one.photo, "date")[0].origin == "album_period"


def test_photos_leaving_an_album_lose_its_period_suggestion(
    db: Session, settings: Settings, login_as: Login
) -> None:
    album = make_album(db, date(1974, 6, 1), date(1974, 8, 31), period_text="Sommer 1974")
    other = make_album(db, date(1980, 1, 1), date(1980, 12, 31), period_text="1980")
    s = make_photo(db, settings, album=album)
    keeps = make_photo(db, settings, album=album)
    run(db, s.photo)
    run(db, keeps.photo)
    (period,) = suggestions(db, s.photo, "date")
    editor = login_as("editor")
    response = editor.request(
        "DELETE", f"/api/v1/albums/{album.id}/photos", json={"photo_ids": [str(s.photo.id)]}
    )
    assert response.status_code == 200
    db.refresh(period)
    assert (period.state, period.decided_by) == ("replaced", None)
    assert len(suggestions(db, keeps.photo, "date")) == 1  # still in the album
    (job,) = photo_jobs(db)
    assert job.payload == {"photo_id": str(s.photo.id)}
    run(db, s.photo)  # the origin album no longer counts once the photo left it
    assert suggestions(db, s.photo, "date") == []
    # joining another album gives that album's period
    editor.post(f"/api/v1/albums/{other.id}/photos", json={"photo_ids": [str(s.photo.id)]})
    run(db, s.photo)
    assert suggestions(db, s.photo, "date")[0].value["text"] == "1980"
