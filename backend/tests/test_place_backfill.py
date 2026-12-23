from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session, SessionTransaction

from tests.jobhelpers import queued
from tests.modelhelpers import add_reader
from tests.suggesthelpers import (
    add_custom,
    make_album,
    make_photo,
    run,
    run_album,
    suggestions,
)
from umseitig.ai import review
from umseitig.config import Settings, get_settings
from umseitig.export.settings import (
    get_content_language,
    get_template,
    set_content_language,
    set_template,
)
from umseitig.jobs import registry
from umseitig.jobs.queue import Priority
from umseitig.models import AppSetting, Job, Photo, Suggestion, User, now
from umseitig.places import backfill
from umseitig.places.backfill import MARKER, schedule_places_backfill
from umseitig.settings_store import get_setting

BODY = {"name": "Grandma's house", "aliases": [], "latitude": 51.1, "longitude": 17.0}


@pytest.fixture(autouse=True)
def job_env(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def photo_with(db: Session, settings: Settings, name: str | None, **fields: Any) -> Photo:
    return make_photo(db, settings, place_name=name, **fields).photo


def run_backfill() -> None:
    registry.get("places.backfill")({})


def test_backfill_queues_names_without_coordinates_and_marks_itself_done(
    db: Session, settings: Settings
) -> None:
    a = photo_with(db, settings, "Breslau")
    photo_with(db, settings, "Breslau", latitude=51.1, longitude=17.0)
    photo_with(db, settings, None)
    photo_with(db, settings, "Breslau", deleted_at=now())
    e = make_album(db, place_name="Breslau")
    make_album(db, place_name="Breslau", latitude=51.1, longitude=17.0)
    run_backfill()
    assert queued(db, "suggest.photo") == [{"photo_id": str(a.id)}]
    assert queued(db, "suggest.album") == [{"album_id": str(e.id)}]
    assert queued(db, "ai.place_synonyms") == []  # no custom place, no reader
    assert db.get_one(AppSetting, MARKER).value is True


def test_synonym_jobs_need_a_custom_place_and_a_reader(db: Session, settings: Settings) -> None:
    a = photo_with(db, settings, "Breslau")
    e = make_album(db, place_name="Breslau")
    add_custom(db, "Oma")
    run_backfill()
    assert queued(db, "ai.place_synonyms") == []  # a place but no reader
    add_reader(db)
    db.query(Job).delete()
    db.commit()
    run_backfill()
    assert queued(db, "ai.place_synonyms") == [
        {"photo_id": str(a.id), "reader": "reader_1"},
        {"album_id": str(e.id), "reader": "reader_1"},
    ]


def test_backfill_is_scheduled_until_done_and_again_after_a_new_place(
    db: Session, login_as: Callable[[str], TestClient]
) -> None:
    schedule_places_backfill(db)
    schedule_places_backfill(db)
    db.commit()
    assert len(queued(db, "places.backfill")) == 1
    db.query(Job).delete()
    db.commit()
    run_backfill()
    schedule_places_backfill(db)
    db.commit()
    assert queued(db, "places.backfill") == []
    assert login_as("editor").post("/api/v1/custom-places", json=BODY).status_code == 201
    db.expire_all()
    assert db.get(AppSetting, MARKER) is None
    assert queued(db, "places.backfill") == [{}]


def test_a_place_added_during_the_backfill_is_not_missed(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo_with(db, settings, "Breslau")
    real = backfill._queue
    calls: list[Any] = []

    def add_place_first(*args: Any) -> None:
        if not calls:
            add_custom(db, "Oma")
        calls.append(args)
        real(*args)

    monkeypatch.setattr(backfill, "_queue", add_place_first)
    run_backfill()
    db.expire_all()
    assert db.get(AppSetting, MARKER) is None
    assert len(queued(db, "places.backfill")) == 1
    run_backfill()
    db.expire_all()
    assert db.get_one(AppSetting, MARKER).value is True


def test_a_place_deleted_during_the_backfill_still_ends_it(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo_with(db, settings, "Breslau")
    place = add_custom(db, "Oma")
    real = backfill._queue

    def delete_place_first(*args: Any) -> None:
        db.delete(place)
        db.commit()
        real(*args)

    monkeypatch.setattr(backfill, "_queue", delete_place_first)
    run_backfill()
    db.expire_all()
    assert db.get_one(AppSetting, MARKER).value is True
    assert queued(db, "places.backfill") == []


def test_a_backfill_commits_in_chunks_and_queues_every_target_once(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = {str(photo_with(db, settings, "Breslau").id) for _ in range(5)}
    ids.add(str(make_album(db, place_name="Breslau").id))
    monkeypatch.setattr(backfill, "CHUNK", 2)
    commits: list[Session] = []

    def count(session: Session, transaction: SessionTransaction) -> None:
        if transaction.parent is None:  # not the savepoint of each enqueue
            commits.append(session)

    event.listen(Session, "after_transaction_end", count)
    try:
        run_backfill()
    finally:
        event.remove(Session, "after_transaction_end", count)
    found = {p["photo_id"] for p in queued(db, "suggest.photo")}
    found |= {p["album_id"] for p in queued(db, "suggest.album")}
    assert found == ids
    assert len(queued(db, "suggest.photo")) == 5
    assert len(commits) == 6  # started, three photo chunks, the album chunk, the end


def test_a_second_backfill_makes_no_second_suggestion(
    db: Session, settings: Settings, places_db: Path, make_user: Callable[..., User]
) -> None:
    photo = photo_with(db, settings, "Breslau")
    run_backfill()
    run(db, photo, places_db)
    (found,) = suggestions(db, photo, "place")
    assert found.origin == "lookup"
    review.ignore(db, make_user("editor"), found.id)
    db.commit()
    db.query(Job).delete()
    db.query(AppSetting).delete()
    db.commit()
    run_backfill()
    run(db, photo, places_db)
    assert suggestions(db, photo, "place") == []
    assert db.scalar(select(func.count()).select_from(Suggestion)) == 1


def test_saving_a_name_without_coordinates_queues_its_completion(
    login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    editor = login_as("editor")
    photo = photo_with(db, settings, None)
    key = f"suggest:place:{photo.id}:{photo.version + 1}"
    r = editor.patch(
        f"/api/v1/photos/{photo.id}", json={"version": photo.version, "place": {"name": "Breslau"}}
    )
    assert r.status_code == 200
    assert queued(db, "suggest.photo") == [{"photo_id": str(photo.id)}]
    assert db.scalar(select(Job.dedupe_key).where(Job.type == "suggest.photo")) == key
    place = {"name": "Breslau", "latitude": 51.1, "longitude": 17.0}
    version = r.json()["version"]
    r = editor.patch(f"/api/v1/photos/{photo.id}", json={"version": version, "place": place})
    assert r.status_code == 200
    assert len(queued(db, "suggest.photo")) == 1

    album = make_album(db)
    r = editor.patch(f"/api/v1/albums/{album.id}", json={"version": 1, "place_name": "Breslau"})
    assert r.status_code == 200
    assert queued(db, "suggest.album") == [{"album_id": str(album.id)}]
    created = editor.post("/api/v1/albums", json={"name": "Trip", "place_name": "Breslau"})
    assert created.status_code == 201
    assert {"album_id": created.json()["id"]} in queued(db, "suggest.album")
    assert len(queued(db, "suggest.album")) == 2
    editor.post(
        "/api/v1/albums",
        json={"name": "Home", "place_name": "Breslau", "latitude": 1.0, "longitude": 2.0},
    )
    assert len(queued(db, "suggest.album")) == 2


def test_accepting_an_edited_album_place_queues_its_completion(
    db: Session, settings: Settings, make_user: Callable[..., User]
) -> None:
    album = make_album(db)
    s = Suggestion(
        album_id=album.id,
        field="place",
        value={"name": "Wroclaw", "latitude": 51.1, "longitude": 17.0},
        value_key="name:wroclaw",
        origin="model",
    )
    db.add(s)
    db.commit()
    review.accept(db, make_user("editor"), s.id, album.version, {"name": "Breslau"})
    db.commit()
    assert queued(db, "suggest.album") == [{"album_id": str(album.id)}]
    db.expire_all()
    key = f"suggest:place:{album.id}:{album.version}"
    assert album.version == 2
    assert db.scalar(select(Job.dedupe_key).where(Job.type == "suggest.album")) == key


def test_only_a_changed_name_or_alias_resets_the_backfill(
    db: Session, login_as: Callable[[str], TestClient]
) -> None:
    editor = login_as("editor")
    place = editor.post("/api/v1/custom-places", json=BODY).json()
    url = f"/api/v1/custom-places/{place['id']}"
    run_backfill()
    db.query(Job).delete()
    db.commit()
    r = editor.patch(url, json={"version": 1, "latitude": 51.2, "longitude": 17.1})
    assert r.status_code == 200
    db.expire_all()
    assert db.get(AppSetting, MARKER) is not None
    assert queued(db, "places.backfill") == []
    r = editor.patch(url, json={"version": 2, "name": "Oma", "aliases": []})
    assert r.status_code == 200
    db.expire_all()
    assert db.get(AppSetting, MARKER) is None
    assert queued(db, "places.backfill") == [{}]


def test_a_rename_while_the_backfill_is_running_queues_another_one(
    db: Session, login_as: Callable[[str], TestClient]
) -> None:
    editor = login_as("editor")
    place = editor.post("/api/v1/custom-places", json=BODY).json()
    db.query(Job).delete()
    db.add(Job(type="places.backfill", state="running", dedupe_key="places.backfill", priority=50))
    db.commit()
    r = editor.patch(f"/api/v1/custom-places/{place['id']}", json={"version": 1, "name": "Oma"})
    assert r.status_code == 200
    assert queued(db, "places.backfill") == [{}]


def test_export_settings_still_read_and_write(db: Session) -> None:
    set_content_language(db, "en", None)
    set_template(db, "{caption}", None)
    assert (get_content_language(db), get_template(db), get_setting(db, "nope", 7)) == (
        "en",
        "{caption}",
        7,
    )


def test_a_save_is_completed_ahead_of_the_analysis_and_the_backfill_is_not(
    db: Session, settings: Settings
) -> None:
    photo = photo_with(db, settings, "Breslau")
    backfill.queue_completion(db, photo)
    db.commit()
    job = db.scalars(select(Job).where(Job.type == "suggest.photo")).one()
    assert job.priority < Priority.ANALYSIS
    db.delete(job)
    db.commit()
    run_backfill()
    job = db.scalars(select(Job).where(Job.type == "suggest.photo")).one()
    assert job.priority == Priority.AI


def test_moving_or_deleting_a_place_refreshes_its_open_suggestions(
    db: Session, settings: Settings, login_as: Callable[[str], TestClient]
) -> None:
    editor = login_as("editor")
    place = editor.post("/api/v1/custom-places", json=BODY).json()
    url = f"/api/v1/custom-places/{place['id']}"
    photo = photo_with(db, settings, "Grandma's house")
    other = photo_with(db, settings, "Breslau")
    album = make_album(db, place_name="Grandma's house")
    run(db, photo)
    run(db, other)
    run_album(db, album)
    assert [s.value["latitude"] for s in suggestions(db, photo, "place")] == [51.1]
    db.query(Job).delete()
    db.commit()

    r = editor.patch(url, json={"version": 1, "latitude": 52.0, "longitude": 18.0})
    assert r.status_code == 200
    assert queued(db, "suggest.photo") == [{"photo_id": str(photo.id)}]
    assert queued(db, "suggest.album") == [{"album_id": str(album.id)}]
    assert {j.priority for j in db.scalars(select(Job))} == {Priority.IMPORT}
    run(db, photo)
    run_album(db, album)
    assert [s.value["latitude"] for s in suggestions(db, photo, "place")] == [52.0]
    assert [s.value["latitude"] for s in suggestions(db, album, "place")] == [52.0]

    db.query(Job).delete()
    db.commit()
    assert editor.delete(url).status_code == 204
    assert queued(db, "suggest.photo") == [{"photo_id": str(photo.id)}]
    run(db, photo)
    run_album(db, album)
    assert suggestions(db, photo, "place") == []
    assert suggestions(db, album, "place") == []


def test_a_bulk_place_edit_looks_for_the_reader_and_queues_the_jobs_once(
    db: Session, settings: Settings, login_as: Callable[[str], TestClient]
) -> None:
    add_custom(db, "Oma")
    add_reader(db)
    photos = [photo_with(db, settings, None) for _ in range(4)]
    items = [{"photo_id": str(p.id), "version": p.version} for p in photos]
    probes: list[str] = []
    inserts: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if statement.startswith("SELECT") and "FROM custom_place" in statement:
            probes.append(statement)
        if statement.startswith("INSERT INTO job"):
            inserts.append(statement)

    event.listen(Engine, "before_cursor_execute", count)
    try:
        r = login_as("editor").post(
            "/api/v1/photos/bulk", json={"items": items, "set": {"place": {"name": "Breslau"}}}
        )
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    assert r.status_code == 200, r.text
    assert len(queued(db, "suggest.photo")) == 4
    assert len(queued(db, "ai.place_synonyms")) == 4
    assert len(probes) == 1
    assert len(inserts) == 1
