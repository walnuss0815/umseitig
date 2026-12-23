import json
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.modelhelpers import MODEL, FakeModel, add_reader, add_side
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
from umseitig.ai import client, read, suggest
from umseitig.ai import origin as origin_module
from umseitig.ai.origin import clear_origin, record_person_write, set_origin
from umseitig.config import Settings
from umseitig.db import lock_rows
from umseitig.jobs import queue, registry, worker
from umseitig.models import Album, AlbumPhoto, AppSetting, ChangeLog, Job, Photo, PhotoSide
from umseitig.storage import previews


def date_value(value: str, precision: str = "day", *, text: str, approximate: bool = False) -> Any:
    return {"value": value, "precision": precision, "approximate": approximate, "text": text}


# --- what a reading becomes ------------------------------------------------------------------


def test_back_reading_becomes_date_text_and_names(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    reading = add_reading(db, s.back, back_result(names=("Opa", "Oma Erna")))
    run(db, s.photo)
    found = by_field(db, s.photo)
    assert sorted(found) == ["back_text", "date", "names"]
    assert found["back_text"].value == "Opa im Garten\n14.6.74"
    assert found["names"].value == "Opa, Oma Erna"
    date_suggestion = found["date"]
    assert date_suggestion.value | {"agreement": None} == date_value(
        "1974-06-14T12:00:00", text="14.6.74"
    ) | {"agreement": None}
    assert date_suggestion.value_key == "1974-06-14T12:00:00|day|False"
    for suggestion in found.values():
        assert suggestion.origin == "model"
        assert suggestion.state == "open"
        assert suggestion.reading_ids == [str(reading.id)]
        assert suggestion.side_id == s.back.id
        assert suggestion.photo_id == s.photo.id
        assert suggestion.album_id is None
    # nothing is saved without review
    assert (s.photo.date_value, s.photo.back_text, s.photo.back_names) == (None, None, None)


def test_running_twice_changes_nothing(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    first = {x.id for x in suggestions(db, s.photo, state=None)}
    run(db, s.photo)
    assert {x.id for x in suggestions(db, s.photo, state=None)} == first


def test_a_read_part_of_day_is_suggested(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(text="Opa 14.6.1974 abends", date="14.6.1974 abends"))
    run(db, s.photo)
    value = by_field(db, s.photo)["date"].value
    assert (value["value"], value["precision"]) == ("1974-06-14T19:00:00", "part_of_day")


@pytest.mark.parametrize("text", ["31.2.74", "13.5.", "1.1.2999", "irgendwann", "Juni 1974 abends"])
def test_a_date_text_that_is_not_a_date_is_not_suggested(
    db: Session, settings: Settings, text: str
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(text=f"Urlaub {text}", date=text))
    run(db, s.photo)
    found = by_field(db, s.photo)
    assert "date" not in found
    assert found["back_text"].value == f"Urlaub {text}"


def test_the_album_period_decides_the_century(db: Session, settings: Settings) -> None:
    album = make_album(db, date(2005, 1, 1), date(2005, 12, 31))
    s = make_photo(db, settings, album=album)
    add_reading(db, s.back, back_result(date="14.6.05"))
    run(db, s.photo)
    assert by_field(db, s.photo)["date"].value["value"] == "2005-06-14T12:00:00"


def test_the_only_album_is_the_context_without_an_origin_album(
    db: Session, settings: Settings
) -> None:
    album = make_album(db, date(2005, 1, 1), date(2005, 12, 31))
    s = make_photo(db, settings, album=album)
    s.photo.origin_album_id = None
    db.commit()
    add_reading(db, s.back, back_result(date="14.6.05"))
    run(db, s.photo)
    assert by_field(db, s.photo)["date"].value["value"] == "2005-06-14T12:00:00"


def test_a_front_gives_a_caption_and_a_date_stamp(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    reading = add_reading(db, s.front, front_result("Zwei Kinder am See", "JUN 74"))
    run(db, s.photo)
    found = by_field(db, s.photo)
    assert found["caption"].value == "Zwei Kinder am See"
    assert found["date"].value["value"] == "1974-06-01T12:00:00"
    assert found["date"].value["precision"] == "month"
    assert found["date"].side_id == s.front.id
    assert found["date"].reading_ids == [str(reading.id)]


def test_a_written_date_beats_a_date_stamp(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.front, front_result(stamp="JUN 74"))
    add_reading(db, s.back, back_result(date="14.6.75"))
    run(db, s.photo)
    (date_suggestion,) = suggestions(db, s.photo, "date")
    assert date_suggestion.value["value"] == "1975-06-14T12:00:00"
    assert date_suggestion.side_id == s.back.id


def test_a_blank_answer_suggests_nothing(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(text="  ", date=" ", names=()))
    add_reading(db, s.front, front_result("", None))
    run(db, s.photo)
    assert suggestions(db, s.photo, state=None) == []


# --- places ----------------------------------------------------------------------------------


def test_a_clear_place_comes_with_coordinates(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo, places_db)
    value = by_field(db, s.photo)["place"].value
    assert (value["name"], value["latitude"], value["longitude"]) == ("Breslau", 51.1, 17.03333)
    assert value["text"] == "Breslau"
    assert (value["source"], isinstance(value["place_id"], int)) == ("geonames", True)
    assert "candidates" not in value


def test_an_unclear_place_offers_candidates(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Neustadt",)))
    run(db, s.photo, places_db)
    suggestion = by_field(db, s.photo)["place"]
    value = suggestion.value
    assert (value["name"], value["latitude"], value["longitude"]) == ("Neustadt", None, None)
    assert len(value["candidates"]) == 4
    assert {"place_id", "name", "country", "admin1", "latitude", "longitude"} <= set(
        value["candidates"][0]
    )
    assert suggestion.value_key == "name:neustadt"


def test_an_unknown_place_is_a_name_only(db: Session, settings: Settings, places_db: Path) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Hinterposemuckel",)))
    run(db, s.photo, places_db)
    value = by_field(db, s.photo)["place"].value
    assert (value["name"], value["latitude"], value["longitude"]) == (
        "Hinterposemuckel",
        None,
        None,
    )
    assert "candidates" not in value


def test_without_a_place_database_the_place_is_a_name(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo)
    value = by_field(db, s.photo)["place"].value
    assert (value["name"], value["latitude"]) == ("Breslau", None)


def test_a_saved_name_without_coordinates_is_completed_not_replaced(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings, place_name="Breslau")
    add_reading(db, s.back, back_result(places=("Neustadt",)))
    run(db, s.photo, places_db)
    found = by_field(db, s.photo)["place"]
    assert (found.origin, found.value["name"], found.value["latitude"], found.reading_ids) == (
        "lookup",
        "Breslau",
        51.1,
        [],
    )


def test_an_unclear_saved_name_offers_candidates(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings, place_name="Neustadt")
    run(db, s.photo, places_db)
    found = by_field(db, s.photo)["place"]
    assert (found.origin, found.value["name"], len(found.value["candidates"])) == (
        "lookup",
        "Neustadt",
        4,
    )


def test_one_exact_custom_match_wins_over_geonames(
    db: Session, settings: Settings, places_db: Path
) -> None:
    place = add_custom(db, "Breslau", lat=1.0, lon=2.0)
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo, places_db)
    v = by_field(db, s.photo)["place"].value
    assert (v["name"], v["latitude"], v["longitude"], v["source"], v["place_id"]) == (
        "Breslau",
        1.0,
        2.0,
        "custom",
        str(place.id),
    )


def test_an_alias_completes_a_saved_name_and_keeps_it(db: Session, settings: Settings) -> None:
    add_custom(db, "Grandma's house", aliases=("Oma's",), lat=51.1, lon=17.0)
    s = make_photo(db, settings, place_name="Oma's")
    run(db, s.photo)
    v = by_field(db, s.photo)["place"].value
    assert (v["name"], v["latitude"], v["custom_name"]) == ("Oma's", 51.1, "Grandma's house")


def test_a_similar_custom_place_is_never_suggested(db: Session, settings: Settings) -> None:
    add_custom(db, "Grandma's house", lat=51.1, lon=17.0)
    s = make_photo(db, settings, place_name="Grandma's place")
    run(db, s.photo)
    assert "place" not in by_field(db, s.photo)
    t = make_photo(db, settings)
    add_reading(db, t.back, back_result(places=("Grandma's place",)))
    run(db, t.photo)
    assert by_field(db, t.photo)["place"].value == {
        "name": "Grandma's place",
        "latitude": None,
        "longitude": None,
        "place_id": None,
        "text": "Grandma's place",
    }


def test_a_saved_place_with_coordinates_is_not_questioned_by_the_same_name(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings, place_name="Oma's", latitude=51.1, longitude=17.0)
    add_reading(db, s.back, back_result(places=("Oma's",)))  # no custom place, no GeoNames match
    run(db, s.photo, places_db)
    assert "place" not in by_field(db, s.photo)
    t = make_photo(db, settings, place_name="Neustadt", latitude=50.0, longitude=8.0)
    add_reading(db, t.back, back_result(places=("Neustadt",)))  # candidates only
    run(db, t.photo, places_db)
    assert "place" not in by_field(db, t.photo)
    # the reader's clear place with other coordinates does not offer to replace the saved ones
    u = make_photo(db, settings, place_name="BRESLAU", latitude=50.0, longitude=17.0)
    add_reading(db, u.back, back_result(places=("Breslau",)))
    run(db, u.photo, places_db)
    assert "place" not in by_field(db, u.photo)


def test_an_album_name_without_coordinates_is_completed(
    db: Session, settings: Settings, places_db: Path
) -> None:
    album = make_album(db, place_name="Breslau")
    run_album(db, album, places_db)
    assert by_field(db, album)["place"].origin == "lookup"
    with_coordinates = make_album(db, place_name="Breslau", latitude=1.0, longitude=2.0)
    run_album(db, with_coordinates, places_db)
    assert "place" not in by_field(db, with_coordinates)


# --- value rules -----------------------------------------------------------------------------


def test_a_new_value_replaces_the_open_suggestion(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (old,) = suggestions(db, s.photo, "names")
    add_reading(db, s.back, back_result(names=("Opa", "Oma")))
    run(db, s.photo)
    (new,) = suggestions(db, s.photo, "names")
    assert new.id != old.id
    assert new.value == "Opa, Oma"
    db.refresh(old)
    assert old.state == "replaced"


def test_the_same_value_keeps_the_open_suggestion_and_adds_the_reading(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings)
    first = add_reading(db, s.back, back_result())
    run(db, s.photo)
    (old,) = suggestions(db, s.photo, "back_text")
    second = add_reading(db, s.back, back_result(), slot="reader_2")
    run(db, s.photo)
    (same,) = suggestions(db, s.photo, "back_text")
    assert same.id == old.id
    assert same.reading_ids == [str(first.id), str(second.id)]


def test_an_ignored_value_does_not_come_back(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (names,) = suggestions(db, s.photo, "names")
    names.state = "ignored"
    db.commit()
    add_reading(db, s.back, back_result(names=("  OPA ",)))  # the same value after folding
    run(db, s.photo)
    assert suggestions(db, s.photo, "names") == []
    add_reading(db, s.back, back_result(names=("Opa", "Oma")))
    run(db, s.photo)
    (other,) = suggestions(db, s.photo, "names")
    assert other.value == "Opa, Oma"


def test_an_ignored_reader_place_does_not_block_its_completion(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(places=("Breslau",)))
    run(db, s.photo, places_db)
    (reader,) = suggestions(db, s.photo, "place")
    reader.state = "ignored"
    s.photo.place_name = "Breslau"
    db.commit()
    run(db, s.photo, places_db)
    (found,) = suggestions(db, s.photo, "place")
    assert (found.origin, found.value["latitude"]) == ("lookup", 51.1)
    assert found.value_key != reader.value_key


def test_an_ignored_completion_does_not_come_back(
    db: Session, settings: Settings, places_db: Path
) -> None:
    s = make_photo(db, settings, place_name="Breslau")
    run(db, s.photo, places_db)
    (found,) = suggestions(db, s.photo, "place")
    found.state = "ignored"
    db.commit()
    run(db, s.photo, places_db)
    assert suggestions(db, s.photo, "place") == []


@pytest.mark.parametrize("state", ["accepted", "edited", "undone", "auto_saved"])
def test_a_decided_value_does_not_come_back(db: Session, settings: Settings, state: str) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (names,) = suggestions(db, s.photo, "names")
    names.state = state
    db.commit()
    run(db, s.photo)
    assert suggestions(db, s.photo, "names") == []


@pytest.mark.parametrize("origin", ["manual", "accepted", "merged"])
def test_a_confirmed_value_is_never_changed_but_a_different_result_is_suggested(
    db: Session, settings: Settings, origin: str
) -> None:
    s = make_photo(db, settings, caption="Mein Titel", back_text="meins", back_names="Ich")
    set_year(s.photo)
    s.photo.place_name = "Zuhause"
    db.commit()
    for field in ("caption", "back_text", "back_names", "date", "place"):
        set_origin(db, s.photo.id, field, origin, None)
    db.commit()
    add_reading(db, s.front, front_result("Etwas anderes", "JUN 74"))
    add_reading(db, s.back, back_result(names=("Opa",), places=("Breslau",)))
    run(db, s.photo)
    # a different result appears as a suggestion, the value itself stays; the saved
    # "Zuhause" has no coordinates, so only its completion is offered, and there is none
    assert sorted(by_field(db, s.photo)) == ["back_text", "caption", "date", "names"]
    db.refresh(s.photo)
    assert (s.photo.caption, s.photo.back_text, s.photo.back_names) == (
        "Mein Titel",
        "meins",
        "Ich",
    )
    assert (s.photo.date_text, s.photo.place_name) == ("1970", "Zuhause")


def test_an_open_suggestion_is_retired_when_the_field_becomes_confirmed(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (names,) = suggestions(db, s.photo, "names")
    s.photo.back_names = "Opa Hans"
    set_origin(db, s.photo.id, "back_names", "manual", None)
    db.commit()
    db.refresh(names)
    assert names.state == "ignored"  # at once, decided by the write of a person
    run(db, s.photo)  # the same result does not come back
    assert suggestions(db, s.photo, "names") == []
    add_reading(db, s.back, back_result(names=("Opa", "Oma")))
    run(db, s.photo)  # a different one may be suggested over the value
    (again,) = suggestions(db, s.photo, "names")
    assert again.value == "Opa, Oma"


def test_a_persons_write_retires_the_open_suggestions_of_that_field_only(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    add_reading(db, s.front, front_result("Zwei Kinder"))
    run(db, s.photo)
    record_person_write(db, s.photo.id, "back_names", "Opa Hans", None)
    set_origin(db, s.photo.id, "date", "auto", None)  # not a person
    db.commit()
    assert sorted(by_field(db, s.photo)) == ["back_text", "caption", "date"]
    record_person_write(db, s.photo.id, "caption", None, None)  # a person clearing it
    set_origin(db, s.photo.id, "back_text", "accepted", None)
    set_origin(db, s.photo.id, "date", "merged", None)
    db.commit()
    assert suggestions(db, s.photo) == []


def test_a_value_without_an_origin_is_suggested_over_but_not_changed(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings, caption="von früher")
    add_reading(db, s.front, front_result("Neu"))
    run(db, s.photo)
    (caption,) = suggestions(db, s.photo, "caption")
    assert caption.value == "Neu"
    assert s.photo.caption == "von früher"


def test_an_auto_value_may_be_suggested_over_but_not_with_itself(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings, caption="Zwei Kinder")
    set_origin(db, s.photo.id, "caption", "auto", None)
    db.commit()
    add_reading(db, s.front, front_result("Zwei Kinder"))
    run(db, s.photo)
    assert suggestions(db, s.photo, "caption") == []  # equal to the current value
    add_reading(db, s.front, front_result("Zwei Kinder am See"))
    run(db, s.photo)
    (caption,) = suggestions(db, s.photo, "caption")
    assert caption.value == "Zwei Kinder am See"


def test_a_value_equal_to_the_current_one_is_not_suggested(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (names,) = suggestions(db, s.photo, "names")
    s.photo.back_names = "opa"
    set_origin(db, s.photo.id, "back_names", "auto", None)
    db.commit()
    run(db, s.photo)
    db.refresh(names)
    assert names.state == "replaced"
    assert suggestions(db, s.photo, "names") == []


def test_a_persons_edit_is_a_decision_an_unrelated_reading_does_not_undo(
    db: Session, settings: Settings, make_user: Any
) -> None:
    user = make_user("editor")
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (names,) = suggestions(db, s.photo, "names")
    s.photo.back_names = "Opa Hans"
    record_person_write(db, s.photo.id, "back_names", "Opa Hans", user.id)
    db.commit()
    db.refresh(names)
    assert (names.state, names.decided_by) == ("ignored", user.id)
    assert names.decided_at is not None
    add_reading(db, s.front, front_result("Zwei Kinder"))  # the job runs for another reading
    run(db, s.photo)
    assert suggestions(db, s.photo, "names") == []
    assert [x.state for x in suggestions(db, s.photo, "names", state=None)] == ["ignored"]
    assert s.photo.back_names == "Opa Hans"


def test_the_analysis_replaces_but_does_not_decide(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (old,) = suggestions(db, s.photo, "names")
    add_reading(db, s.back, back_result(names=("Oma",)))
    run(db, s.photo)
    db.refresh(old)
    assert (old.state, old.decided_by, old.decided_at) == ("replaced", None, None)


# --- which readings count --------------------------------------------------------------------


def test_the_latest_good_reading_of_a_reader_counts(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    add_reading(db, s.back, None, error="timeout")
    add_reading(db, s.back, None, error="schema_mismatch")
    run(db, s.photo)
    assert by_field(db, s.photo)["names"].value == "Opa"


def test_a_reading_of_an_older_edit_version_is_ignored(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    s.back.edit_version += 1
    db.commit()
    run(db, s.photo)
    assert suggestions(db, s.photo, state=None) == []


def test_a_reading_made_for_another_kind_is_ignored_after_a_swap(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings)
    # what is now the front was read as a back, and the back as a front
    add_reading(db, s.front, back_result(names=("Opa",)), task="back")
    add_reading(db, s.back, front_result("Zwei Kinder", "JUN 74"), task="front")
    run(db, s.photo)
    assert suggestions(db, s.photo, state=None) == []
    add_reading(db, s.front, front_result("Zwei Kinder"))
    run(db, s.photo)
    assert sorted(by_field(db, s.photo)) == ["caption"]


def test_an_old_suggestion_goes_after_a_swap(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    run(db, s.photo)
    (names,) = suggestions(db, s.photo, "names")
    # like `check.swap`: a photo never holds two sides of one kind, not even for a moment
    s.back.photo_id = None
    db.flush()
    s.front.kind = "back"
    db.flush()
    s.back.kind, s.back.photo_id = "front", s.photo.id
    db.commit()
    run(db, s.photo)
    db.refresh(names)
    assert names.state == "replaced"
    assert suggestions(db, s.photo) == []


def test_a_hidden_or_trashed_photo_gets_nothing(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(names=("Opa",)))
    s.photo.visible = False
    db.commit()
    run(db, s.photo)
    assert suggestions(db, s.photo, state=None) == []


# --- two readers -----------------------------------------------------------------------------


def test_two_readers_that_agree_are_recorded(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    first = add_reading(db, s.back, back_result())
    second = add_reading(db, s.back, back_result(date="14.06.1974"), slot="reader_2")
    run(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")
    assert found.reading_ids == [str(first.id), str(second.id)]
    assert found.value["agreement"] is True
    assert found.value["value"] == "1974-06-14T12:00:00"


def test_two_readers_that_differ_are_recorded(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    first = add_reading(db, s.back, back_result(date="14.6.74"))
    add_reading(db, s.back, back_result(date="14.6.75"), slot="reader_2")
    run(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")
    assert found.value["agreement"] is False
    assert found.value["value"] == "1974-06-14T12:00:00"  # the first reader's
    assert found.reading_ids == [str(first.id)]  # only the readings that came to this value


def test_the_other_readers_value_is_suggested_when_the_first_was_decided(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result(date="14.6.74"))
    second = add_reading(db, s.back, back_result(date="14.6.75"), slot="reader_2")
    run(db, s.photo)
    (first,) = suggestions(db, s.photo, "date")
    first.state = "ignored"
    db.commit()
    run(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")
    assert found.value["value"] == "1975-06-14T12:00:00"
    assert found.reading_ids == [str(second.id)]


def test_one_reader_is_no_agreement(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result())
    run(db, s.photo)
    assert suggestions(db, s.photo, "date")[0].value["agreement"] is False


# --- the album period ---------------------------------------------------------------------


def period_album(db: Session) -> Album:
    return make_album(db, date(1974, 6, 1), date(1974, 8, 31), period_text="Sommer 1974")


def test_the_album_period_is_suggested_when_no_reading_gives_a_date(
    db: Session, settings: Settings
) -> None:
    album = period_album(db)
    s = make_photo(db, settings, album=album)
    add_reading(db, s.back, back_result(date=None))
    run(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")
    assert found.origin == "album_period" and found.state == "open"
    assert found.reading_ids == [] and found.side_id is None
    assert found.value["value"] == "1974-06-01T12:00:00"
    assert (found.value["precision"], found.value["approximate"]) == ("season", True)
    assert found.value["text"] == "Sommer 1974"
    assert found.value_key.startswith("period:")
    run(db, s.photo)
    assert len(suggestions(db, s.photo, "date", state=None)) == 1


def test_the_album_period_is_suggested_for_a_photo_without_readings(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings, album=period_album(db))
    run(db, s.photo)
    assert suggestions(db, s.photo, "date")[0].origin == "album_period"


def test_the_period_comes_when_the_read_date_was_decided(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings, album=period_album(db))
    add_reading(db, s.back, back_result(date="14.6.74"))
    run(db, s.photo)
    (read,) = suggestions(db, s.photo, "date")
    read.state = "ignored"
    db.commit()
    run(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")
    assert found.origin == "album_period"
    found.state = "ignored"
    db.commit()
    run(db, s.photo)
    assert suggestions(db, s.photo, "date") == []


def test_a_date_read_from_the_photo_replaces_the_period_suggestion(
    db: Session, settings: Settings
) -> None:
    s = make_photo(db, settings, album=period_album(db))
    run(db, s.photo)
    (by_period,) = suggestions(db, s.photo, "date")
    add_reading(db, s.back, back_result(date="14.6.74"))
    run(db, s.photo)
    (by_reading,) = suggestions(db, s.photo, "date")
    assert by_reading.origin == "model" and by_reading.id != by_period.id
    db.refresh(by_period)
    assert by_period.state == "replaced"


def test_no_period_suggestion_without_a_period_or_a_context_album(
    db: Session, settings: Settings
) -> None:
    plain = make_photo(db, settings, album=make_album(db))
    run(db, plain.photo)
    assert suggestions(db, plain.photo) == []
    first, second = period_album(db), period_album(db)
    many = make_photo(db, settings, album=first)
    many.photo.origin_album_id = None
    in_albums(db, many, second)
    run(db, many.photo)
    assert suggestions(db, many.photo, "date") == []


def test_an_ignored_period_suggestion_stays_ignored(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings, album=period_album(db))
    run(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")
    found.state = "ignored"
    db.commit()
    run(db, s.photo)
    assert suggestions(db, s.photo, "date") == []


def test_a_period_never_overwrites_a_date(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings, album=period_album(db))
    set_year(s.photo)
    set_origin(db, s.photo.id, "date", "manual", None)
    db.commit()
    run(db, s.photo)
    assert s.photo.date_text == "1970"
    assert suggestions(db, s.photo, "date") == []  # a period only dates what has no date


def test_a_new_period_queues_the_photos_of_the_album(db: Session, settings: Settings) -> None:
    album = period_album(db)
    s = make_photo(db, settings, album=album)
    make_photo(db, settings)  # elsewhere
    make_photo(db, settings, album=album, visible=False)
    suggest.queue_period(db, album)
    db.commit()
    (job,) = jobs(db, "suggest.photo")
    assert job.payload == {"photo_id": str(s.photo.id)}
    suggest.queue_period(db, album)
    assert len(jobs(db, "suggest.photo")) == 1  # the same version: the same job


# --- the envelope ----------------------------------------------------------------------------


def envelope(db: Session, settings: Settings, album: Album) -> PhotoSide:
    side = add_side(db, settings, "envelope", None)
    album.envelope_side_id = side.id
    db.commit()
    return side


def test_the_album_is_locked_before_its_suggestions_are_made(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked: list[str] = []
    real = lock_rows

    def spy(db: Session, model: Any, ids: Any) -> Any:
        locked.append(model.__name__)
        return real(db, model, ids)

    monkeypatch.setattr(suggest, "lock_rows", spy)
    album = make_album(db)
    run_album(db, album)
    assert locked == ["Album"]


def test_an_envelope_gives_album_suggestions(
    db: Session, settings: Settings, places_db: Path
) -> None:
    album = make_album(db)
    side = envelope(db, settings, album)
    reading = add_reading(db, side, envelope_result("Sommer 1974", ("Breslau",), "Bilder von Opa"))
    run_album(db, album, places_db)
    found = by_field(db, album)
    assert sorted(found) == ["notes", "period", "place"]
    assert found["period"].value["text"] == "Sommer 1974"
    assert (found["period"].value["start"], found["period"].value["end"]) == (
        "1974-06-01",
        "1974-08-31",
    )
    assert found["place"].value["name"] == "Breslau"
    assert found["notes"].value == "Bilder von Opa"
    for suggestion in found.values():
        assert suggestion.photo_id is None
        assert suggestion.album_id == album.id
        assert suggestion.side_id == side.id
        assert suggestion.reading_ids == [str(reading.id)]
        assert suggestion.origin == "model"
    run_album(db, album, places_db)
    assert len(suggestions(db, album, state=None)) == 3


def test_an_envelope_never_changes_what_the_album_has(db: Session, settings: Settings) -> None:
    album = make_album(
        db,
        date(1980, 1, 1),
        date(1980, 12, 31),
        period_text="1980",
        place_name="Zuhause",
        notes="x",
    )
    side = envelope(db, settings, album)
    add_reading(db, side, envelope_result("Sommer 1974", ("Breslau",), "Bilder"))
    run_album(db, album)
    assert suggestions(db, album, state=None) == []


def test_a_bad_period_text_is_not_suggested(db: Session, settings: Settings) -> None:
    album = make_album(db)
    side = envelope(db, settings, album)
    add_reading(db, side, envelope_result("31.2.74", (), None))
    run_album(db, album)
    assert suggestions(db, album, state=None) == []


# --- auto-save -------------------------------------------------------------------------------


def auto_on(db: Session) -> None:
    db.merge(AppSetting(key="ai.auto_save_dates", value=True))
    db.commit()


def two_readers(
    db: Session,
    s: Any,
    first: dict[str, Any] | None = None,
    second: dict[str, Any] | None = None,
    **fields: Any,
) -> None:
    add_reading(db, s.back, first or back_result(), **fields)
    add_reading(db, s.back, second or back_result(), slot="reader_2", **fields)


def saved(db: Session, photo: Photo) -> bool:
    db.refresh(photo)
    return photo.date_value is not None


def test_a_date_two_readers_agree_on_is_saved_as_auto(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s)
    version = s.photo.version
    run(db, s.photo)
    db.refresh(s.photo)
    assert s.photo.date_value == day("1974-06-14")
    assert (s.photo.date_precision, s.photo.date_approximate, s.photo.date_text) == (
        "day",
        False,
        "14.6.74",
    )
    assert s.photo.version == version + 1
    origin = origin_of(db, s.photo, "date")
    assert origin is not None and origin.origin == "auto" and origin.set_by is None
    (done,) = suggestions(db, s.photo, "date", state="auto_saved")
    assert origin.suggestion_id == done.id
    assert done.decided_by is None and done.decided_at is not None
    (change,) = db.scalars(
        select(ChangeLog).where(ChangeLog.photo_id == s.photo.id, ChangeLog.field == "date")
    )
    assert change.changed_by is None
    assert change.old_value is not None and change.new_value is not None
    assert change.old_value["value"] is None
    assert change.new_value["value"] == "1974-06-14T12:00:00"
    assert suggestions(db, s.photo, "date") == []
    # the other fields still wait for a person
    assert suggestions(db, s.photo, "back_text")


def test_auto_save_writes_the_date_as_auto_without_a_manual_step(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s)
    written: list[tuple[str, str]] = []
    retired: list[str] = []
    original = origin_module.set_origin

    def spy(db: Session, photo_id: UUID, field: str, origin: str, *args: Any) -> None:
        written.append((field, origin))
        original(db, photo_id, field, origin, *args)

    monkeypatch.setattr(origin_module, "set_origin", spy)
    monkeypatch.setattr(origin_module, "retire_open", lambda *args: retired.append("date"))

    run(db, s.photo)

    assert written == [("date", "auto")]
    assert retired == []  # no transient manual state that would ignore the suggestion
    assert suggestions(db, s.photo, "date", state="auto_saved")


def test_auto_save_is_off_by_default(db: Session, settings: Settings) -> None:
    s = make_photo(db, settings)
    two_readers(db, s)
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_needs_a_second_reader(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result())
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_needs_the_same_date_from_both(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s, back_result(date="14.6.74"), back_result(date="14.6.75"))
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_needs_two_different_models(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s, model=MODEL)
    run(db, s.photo)
    assert not saved(db, s.photo)


def test_the_same_calculated_date_from_different_texts_counts(
    db: Session, settings: Settings
) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(
        db,
        s,
        back_result("am 14.6.74", "14.6.74"),
        back_result("14. Juni 1974 war es", "14. Juni 1974"),
    )
    run(db, s.photo)
    assert saved(db, s.photo)


def test_auto_blocks_a_date_that_needed_the_album_period_to_pick_the_century(
    db: Session, settings: Settings
) -> None:
    auto_on(db)
    album = make_album(db, date(2005, 1, 1), date(2005, 12, 31))
    s = make_photo(db, settings, album=album)
    two_readers(db, s, back_result(date="14.6.05"), back_result(date="14.6.05"))
    run(db, s.photo)
    assert not saved(db, s.photo)
    (found,) = suggestions(db, s.photo, "date")  # still suggested, a person decides
    assert found.value["value"] == "2005-06-14T12:00:00"


def test_auto_accepts_a_four_digit_year_inside_the_album_period(
    db: Session, settings: Settings
) -> None:
    auto_on(db)
    album = make_album(db, date(2005, 1, 1), date(2005, 12, 31))
    s = make_photo(db, settings, album=album)
    two_readers(db, s, back_result(date="14.6.2005"), back_result(date="14.6.2005"))
    run(db, s.photo)
    assert saved(db, s.photo)


@pytest.mark.parametrize("text", ["13.5.", "31.2.74", "irgendwann"])
def test_auto_blocks_a_text_the_rules_reject(db: Session, settings: Settings, text: str) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s, back_result(f"am {text}", text), back_result(f"am {text}", text))
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert suggestions(db, s.photo, "date") == []


def test_auto_blocks_a_date_outside_the_album_period(db: Session, settings: Settings) -> None:
    auto_on(db)
    album = make_album(db, date(1980, 1, 1), date(1985, 12, 31))
    s = make_photo(db, settings, album=album)
    two_readers(db, s)
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_blocks_a_year_that_reaches_outside_the_album_period(
    db: Session, settings: Settings
) -> None:
    auto_on(db)
    album = make_album(db, date(1974, 6, 1), date(1974, 8, 31))
    s = make_photo(db, settings, album=album)
    two_readers(db, s, back_result(date="1974"), back_result(date="1974"))
    run(db, s.photo)
    assert not saved(db, s.photo)


def test_auto_accepts_a_date_inside_the_album_period(db: Session, settings: Settings) -> None:
    auto_on(db)
    album = make_album(db, date(1974, 1, 1), date(1974, 12, 31))
    s = make_photo(db, settings, album=album)
    two_readers(db, s)
    run(db, s.photo)
    assert saved(db, s.photo)


def test_auto_never_replaces_a_date_a_person_set(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    set_year(s.photo)
    set_origin(db, s.photo.id, "date", "manual", None)
    db.commit()
    two_readers(db, s)
    run(db, s.photo)
    db.refresh(s.photo)
    assert s.photo.date_text == "1970"
    (found,) = suggestions(db, s.photo, "date")  # a person decides
    assert found.value["value"] == "1974-06-14T12:00:00"


@pytest.mark.parametrize("origin", ["accepted", "merged"])
def test_auto_never_replaces_a_confirmed_date(db: Session, settings: Settings, origin: str) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    set_year(s.photo)
    set_origin(db, s.photo.id, "date", origin, None)
    db.commit()
    two_readers(db, s)
    run(db, s.photo)
    db.refresh(s.photo)
    assert s.photo.date_text == "1970"
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_does_not_overwrite_a_date_with_no_origin(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    set_year(s.photo)
    db.commit()
    two_readers(db, s)
    run(db, s.photo)
    db.refresh(s.photo)
    assert s.photo.date_text == "1970"


def test_auto_blocks_a_date_a_person_set_and_cleared(
    db: Session, settings: Settings, make_user: Any
) -> None:
    auto_on(db)
    user = make_user("editor")
    s = make_photo(db, settings)
    empty = {"value": None, "precision": None, "approximate": False, "text": None}
    typed = {"value": "1970-01-01T12:00:00", "precision": "year", "approximate": False}
    typed |= {"text": "1970"}
    for old, new in ((empty, typed), (typed, empty)):
        db.add(
            ChangeLog(
                photo_id=s.photo.id, field="date", old_value=old, new_value=new, changed_by=user.id
            )
        )
    db.commit()
    two_readers(db, s)
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_ignores_what_the_system_wrote_before(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    db.add(
        ChangeLog(
            photo_id=s.photo.id, field="date", old_value=None, new_value=None, changed_by=None
        )
    )
    db.commit()
    two_readers(db, s)
    run(db, s.photo)
    assert saved(db, s.photo)


def in_albums(db: Session, s: Any, *albums: Album) -> None:
    for album in albums:
        db.add(AlbumPhoto(album_id=album.id, photo_id=s.photo.id, position=0))
    db.commit()


def test_auto_needs_the_date_inside_every_album_period(db: Session, settings: Settings) -> None:
    auto_on(db)
    both = make_album(db, date(1974, 1, 1), date(1975, 12, 31))
    elsewhere = make_album(db, date(1980, 1, 1), date(1985, 12, 31))
    s = make_photo(db, settings)  # no origin album: no single context album
    in_albums(db, s, both, elsewhere)
    two_readers(db, s)
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_auto_accepts_a_date_inside_all_album_periods(db: Session, settings: Settings) -> None:
    auto_on(db)
    one = make_album(db, date(1974, 1, 1), date(1975, 12, 31))
    two = make_album(db, date(1970, 1, 1), date(1979, 12, 31))
    plain = make_album(db)  # no period set
    s = make_photo(db, settings)
    in_albums(db, s, one, two, plain)
    two_readers(db, s)
    run(db, s.photo)
    assert saved(db, s.photo)


def test_auto_does_not_overwrite_an_earlier_auto_date_but_suggests(
    db: Session, settings: Settings
) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s)
    run(db, s.photo)
    two_readers(db, s, back_result(date="14.6.75"), back_result(date="14.6.75"))
    run(db, s.photo)
    db.refresh(s.photo)
    assert s.photo.date_value == day("1974-06-14")
    (found,) = suggestions(db, s.photo, "date")
    assert found.value["value"] == "1975-06-14T12:00:00"


def test_auto_needs_each_date_text_in_its_own_back_text(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s, back_result(), back_result(text="Opa im Garten", date="14.6.74"))
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert len(suggestions(db, s.photo, "date")) == 1


def test_the_verbatim_check_needs_whole_words(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    one = back_result("Opa 114.6.745", "14.6.74")
    two_readers(db, s, one, back_result())
    run(db, s.photo)
    assert not saved(db, s.photo)


def test_the_verbatim_check_ignores_whitespace(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    one = back_result("am 14.  Juni\n  74  Opa", "14. Juni 74")
    two = back_result("14.6.74 Opa", "14.6.74")
    two_readers(db, s, one, two)
    run(db, s.photo)
    assert saved(db, s.photo)


def test_the_second_reading_completes_the_auto_save(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    add_reading(db, s.back, back_result())
    run(db, s.photo)
    (waiting,) = suggestions(db, s.photo, "date")
    add_reading(db, s.back, back_result(), slot="reader_2")
    run(db, s.photo)
    assert saved(db, s.photo)
    db.refresh(waiting)
    assert waiting.state == "auto_saved"
    assert len(waiting.reading_ids) == 2


def test_auto_does_not_return_after_the_date_was_cleared(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    two_readers(db, s)
    run(db, s.photo)
    s.photo.date_value = s.photo.date_precision = s.photo.date_text = None
    clear_origin(db, s.photo.id, "date")
    db.commit()
    run(db, s.photo)
    assert not saved(db, s.photo)
    assert suggestions(db, s.photo, "date") == []


def test_a_front_date_stamp_is_never_saved_unreviewed(db: Session, settings: Settings) -> None:
    auto_on(db)
    s = make_photo(db, settings)
    add_reading(db, s.front, front_result(stamp="JUN 74"))
    add_reading(db, s.front, front_result(stamp="JUN 74"), slot="reader_2")
    run(db, s.photo)
    assert not saved(db, s.photo)


# --- the jobs --------------------------------------------------------------------------------


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(client, "TRANSPORT", fake.transport)
    monkeypatch.setattr(read, "get_settings", lambda: settings)
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    monkeypatch.setattr(suggest, "get_settings", lambda: settings)
    return fake


def read_payload(side: PhotoSide) -> dict[str, Any]:
    return {"side_id": str(side.id), "edit_version": side.edit_version, "reader": "reader_1"}


def jobs(db: Session, kind: str) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type == kind)))


def test_a_stored_reading_queues_the_suggestions(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    s = make_photo(db, settings)
    add_reader(db)
    registry.get("ai.read_back")(read_payload(s.back))
    (job,) = jobs(db, "suggest.photo")
    assert job.payload == {"photo_id": str(s.photo.id)}
    assert job.priority == 40  # AI priority
    registry.get("suggest.photo")(job.payload)
    assert sorted(by_field(db, s.photo)) == ["back_text", "date", "names"]


def test_a_reading_that_failed_queues_nothing(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    s = make_photo(db, settings)
    add_reader(db)
    fake.answers = ["not json", "still not json"]
    registry.get("ai.read_back")(read_payload(s.back))
    assert jobs(db, "suggest.photo") == []


def test_each_reading_queues_its_own_job(db: Session, settings: Settings, fake: FakeModel) -> None:
    s = make_photo(db, settings)
    add_reader(db)
    fake.answers = [json.dumps(back_result()), json.dumps(back_result())]
    registry.get("ai.read_back")(read_payload(s.back))
    registry.get("ai.read_back")(read_payload(s.back) | {"again": True})
    assert len(jobs(db, "suggest.photo")) == 2


def test_an_envelope_reading_queues_the_album(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    album = make_album(db)
    side = envelope(db, settings, album)
    add_reader(db)
    fake.answers = [json.dumps(envelope_result())]
    registry.get("ai.read_envelope")(read_payload(side))
    (job,) = jobs(db, "suggest.album")
    assert job.payload == {"album_id": str(album.id)}
    registry.get("suggest.album")(job.payload)
    assert "period" in by_field(db, album)


def test_the_jobs_ignore_a_photo_or_album_that_is_gone(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    registry.get("suggest.photo")({"photo_id": str(uuid4())})
    registry.get("suggest.album")({"album_id": str(uuid4())})


def test_the_job_is_registered_in_the_main_worker() -> None:
    assert worker._suggest is suggest  # type: ignore[attr-defined]
    assert registry.get("suggest.photo") is not registry.get("suggest.album")


def test_the_job_type_runs_on_the_main_loop() -> None:
    assert not "suggest.photo".startswith(tuple(p.rstrip("*") for p in queue.AI_TYPES))
