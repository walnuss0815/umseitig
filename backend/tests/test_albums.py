import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select, update
from sqlalchemy.orm import Session

from tests.test_import_models import make_side, make_source
from umseitig.config import Settings
from umseitig.jobs.queue import Priority, enqueue
from umseitig.library.history import field_value
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    SourceFile,
    User,
)
from umseitig.storage.originals import original_relpath
from umseitig.storage.previews import preview_relpaths

SHA = "ab" * 32


def add_album(db: Session, name: str = "Album", **fields: object) -> Album:
    album = Album(name=name, **fields)
    db.add(album)
    db.flush()
    return album


def add_photo(
    db: Session,
    album: Album | None = None,
    day: date | None = None,
    *,
    visible: bool = True,
    deleted: bool = False,
) -> tuple[Photo, PhotoSide]:
    photo = Photo(
        visible=visible,
        date_value=datetime(day.year, day.month, day.day, 12) if day else None,
        date_precision="day" if day else None,
        deleted_at=datetime.now(UTC) if deleted else None,
    )
    db.add(photo)
    db.flush()
    front = make_side(make_source(db), kind="front", photo_id=photo.id)
    db.add(front)
    if album:
        position = len(list(db.scalars(select(AlbumPhoto).where(AlbumPhoto.album_id == album.id))))
        db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=position))
    db.flush()
    return photo, front


def add_envelope(db: Session, album: Album, sha256: str | None = None) -> PhotoSide:
    source = make_source(db)
    source.sha256 = sha256
    envelope = make_side(source, kind="envelope")
    db.add(envelope)
    db.flush()
    album.envelope_side_id = envelope.id
    db.flush()
    return envelope


@pytest.fixture
def editor(login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def test_envelope_is_the_cover_and_never_a_photo(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album)
    add_photo(db, album, date(1974, 6, 14))
    db.commit()
    [item] = editor.get("/api/v1/albums").json()
    assert item["cover"] == {"side_id": str(envelope.id), "edit_version": 0}
    assert envelope.photo_id is None
    assert db.scalars(select(PhotoSide.photo_id).where(PhotoSide.id == envelope.id)).one() is None
    assert item["photo_count"] == 1


def test_cover_precedence(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    add_photo(db, album)
    _, first_front = add_photo(db, album, date(1974, 6, 14))
    _, later_front = add_photo(db, album, date(1980, 1, 1))
    db.commit()
    assert editor.get("/api/v1/albums").json()[0]["cover"]["side_id"] == str(first_front.id)
    envelope = add_envelope(db, album)
    db.commit()
    assert editor.get("/api/v1/albums").json()[0]["cover"]["side_id"] == str(envelope.id)
    response = editor.patch(
        f"/api/v1/albums/{album.id}", json={"cover_side_id": str(later_front.id), "version": 1}
    )
    assert response.status_code == 200
    first_front.edit_version = 4
    later_front.edit_version = 7
    db.commit()
    [item] = editor.get("/api/v1/albums").json()
    assert item["cover"] == {"side_id": str(later_front.id), "edit_version": 7}
    assert editor.get(f"/api/v1/albums/{album.id}").json()["cover_side_id"] == str(later_front.id)
    # a chosen cover whose album_photo row is gone no longer counts, whatever removed it
    db.execute(delete(AlbumPhoto).where(AlbumPhoto.photo_id == later_front.photo_id))
    db.commit()
    assert editor.get("/api/v1/albums").json()[0]["cover"]["side_id"] == str(envelope.id)
    db.execute(update(Album).values(envelope_side_id=None))
    db.commit()
    assert editor.get("/api/v1/albums").json()[0]["cover"]["side_id"] == str(first_front.id)


def test_cover_skips_trashed_and_hidden_photos(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    add_photo(db, album, date(1970, 1, 1), deleted=True)
    add_photo(db, album, date(1971, 1, 1), visible=False)
    _, shown = add_photo(db, album, date(1990, 1, 1))
    db.commit()
    [item] = editor.get("/api/v1/albums").json()
    assert item["cover"]["side_id"] == str(shown.id)
    album.cover_side_id = db.scalars(select(PhotoSide.id).where(PhotoSide.id != shown.id)).first()
    db.commit()
    assert editor.get("/api/v1/albums").json()[0]["cover"]["side_id"] == str(shown.id)


def test_list_order_and_counts(editor: TestClient, db: Session) -> None:
    undated = add_album(db, "Aaa")
    late = add_album(db, "Late", period_start=date(1990, 1, 1), period_end=date(1990, 12, 31))
    early_b = add_album(db, "B", period_start=date(1970, 1, 1), period_end=date(1970, 12, 31))
    early_a = add_album(db, "A", period_start=date(1970, 1, 1), period_end=date(1970, 12, 31))
    add_photo(db, late, date(1990, 5, 1))
    add_photo(db, late)
    add_photo(db, late, date(1990, 5, 2), visible=False)
    add_photo(db, late, date(1990, 5, 3), deleted=True)
    db.commit()
    items = editor.get("/api/v1/albums").json()
    assert [i["name"] for i in items] == ["A", "B", "Late", "Aaa"]
    by_name = {i["name"]: i for i in items}
    assert (by_name["Late"]["photo_count"], by_name["Late"]["dated_count"]) == (2, 1)
    assert (by_name["A"]["photo_count"], by_name["A"]["cover"]) == (0, None)
    assert {undated.id, early_a.id, early_b.id} <= {uuid.UUID(i["id"]) for i in items}


def test_create_and_read(editor: TestClient) -> None:
    response = editor.post(
        "/api/v1/albums",
        json={"name": " Urlaub ", "description": "d", "notes": "n", "place_name": "Rom"}
        | {"latitude": 41.9, "longitude": 12.5, "period_text": "Sommer 1974"},
    )
    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "Urlaub"
    assert created["version"] == 1
    assert (created["period_start"], created["period_end"]) == ("1974-06-01", "1974-08-31")
    assert editor.get(f"/api/v1/albums/{created['id']}").json() == created
    assert editor.get(f"/api/v1/albums/{uuid.uuid4()}").status_code == 404
    assert editor.post("/api/v1/albums", json={"name": "  "}).status_code == 422


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("14.6.1974", "1974-06-14", "1974-06-14"),
        ("Juni 1974", "1974-06-01", "1974-06-30"),
        ("Februar 1976", "1976-02-01", "1976-02-29"),
        ("Dezember 1974", "1974-12-01", "1974-12-31"),
        ("1974", "1974-01-01", "1974-12-31"),
        ("Frühjahr 1974", "1974-03-01", "1974-05-31"),
        ("Sommer 1974", "1974-06-01", "1974-08-31"),
        ("Winter 1974/75", "1974-12-01", "1975-02-28"),
        ("Winter 1975/76", "1975-12-01", "1976-02-29"),
        ("70er", "1970-01-01", "1979-12-31"),
        ("1974–76", "1974-01-01", "1976-12-31"),
        ("1974–76.", "1974-01-01", "1976-12-31"),
        ("ca. 1974-1976", "1974-01-01", "1976-12-31"),
        ("Ostern 1974", "1974-04-14", "1974-04-14"),
    ],
)
def test_period_text_sets_the_period(editor: TestClient, text: str, start: str, end: str) -> None:
    created = editor.post("/api/v1/albums", json={"name": "A", "period_text": text}).json()
    assert (created["period_text"], created["period_start"], created["period_end"]) == (
        text,
        start,
        end,
    )


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("32.13.1974", "invalid_date"),
        ("2999", "future"),
        ("blah", "unrecognised"),
        ("13.5.", "no_year"),
    ],
)
def test_rejected_period_saves_nothing(
    editor: TestClient, db: Session, text: str, code: str
) -> None:
    response = editor.post("/api/v1/albums", json={"name": "A", "period_text": text})
    assert (response.status_code, response.json()["detail"]) == (422, code)
    album = add_album(db)
    db.commit()
    response = editor.patch(f"/api/v1/albums/{album.id}", json={"period_text": text, "version": 1})
    assert (response.status_code, response.json()["detail"]) == (422, code)
    assert db.scalars(select(Album)).all() == [album]
    db.refresh(album)
    assert (album.version, album.period_text) == (1, None)


def test_patch_is_partial_and_versioned(editor: TestClient, db: Session) -> None:
    album = add_album(db, "Old", description="keep", period_text="1974")
    album.period_start, album.period_end = date(1974, 1, 1), date(1974, 12, 31)
    db.commit()
    url = f"/api/v1/albums/{album.id}"
    response = editor.patch(url, json={"name": "New", "version": 1})
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["description"], body["period_start"], body["version"]) == (
        "New",
        "keep",
        "1974-01-01",
        2,
    )
    stale = editor.patch(url, json={"name": "Mine", "version": 1})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "version_conflict"
    assert stale.json()["current"] == body
    cleared = editor.patch(url, json={"period_text": "", "description": None, "version": 2}).json()
    assert (cleared["period_text"], cleared["period_start"], cleared["period_end"]) == (
        None,
        None,
        None,
    )
    assert cleared["description"] is None
    assert editor.patch(url, json={"name": "x"}).status_code == 422
    assert editor.patch(f"/api/v1/albums/{uuid.uuid4()}", json={"version": 1}).status_code == 404


def test_patch_coordinates_come_in_pairs(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    db.commit()
    url = f"/api/v1/albums/{album.id}"
    assert editor.patch(url, json={"latitude": 10.0, "version": 1}).status_code == 422
    assert editor.patch(url, json={"latitude": 91, "longitude": 1, "version": 1}).status_code == 422
    ok = editor.patch(url, json={"latitude": 10.0, "longitude": 20.0, "version": 1})
    assert ok.status_code == 200


def test_cover_must_be_a_front_in_the_album_or_its_envelope(
    editor: TestClient, db: Session
) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album)
    _, inside = add_photo(db, album)
    _, outside = add_photo(db, add_album(db, "Other"))
    _, back_owner = add_photo(db, album)
    back = make_side(make_source(db), kind="back", photo_id=back_owner.photo_id)
    db.add(back)
    url = f"/api/v1/albums/{album.id}"
    _, hidden_front = add_photo(db, album, visible=False)
    _, trashed_front = add_photo(db, album, deleted=True)
    db.commit()
    for bad in (outside.id, back.id, uuid.uuid4(), hidden_front.id, trashed_front.id):
        response = editor.patch(url, json={"cover_side_id": str(bad), "version": 1})
        assert response.status_code == 422
    version = 1
    for good in (inside.id, envelope.id, None):
        response = editor.patch(
            url, json={"cover_side_id": str(good) if good else None, "version": version}
        )
        assert response.status_code == 200
        assert response.json()["cover_side_id"] == (str(good) if good else None)
        version += 1


def test_delete_keeps_photos_and_clears_references(
    editor: TestClient, db: Session, settings: Settings, make_user: Callable[..., User]
) -> None:
    album = add_album(db)
    photo, front = add_photo(db, album)
    photo.origin_album_id = album.id
    owner = make_user("editor", username="owner")
    session = ImportSession(
        user_id=owner.id,
        album_id=album.id,
        kind="upload",
        pairing_mode="two_page",
        expects_envelope=False,
    )
    db.add(session)
    db.commit()
    url = f"/api/v1/albums/{album.id}"
    assert editor.delete(url).status_code == 204
    db.expire_all()
    assert db.scalars(select(Album)).all() == []
    assert db.get(Photo, photo.id) is not None
    assert db.get(PhotoSide, front.id) is not None
    assert photo.origin_album_id is None
    assert session.album_id is None
    assert db.scalars(select(AlbumPhoto)).all() == []
    assert editor.delete(url).status_code == 404


def write(settings: Settings, relpath: str) -> Path:
    path = settings.data_dir / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


@pytest.fixture(autouse=True)
def _old_files(monkeypatch: pytest.MonkeyPatch) -> None:
    # the cleanup spares files touched within the hour, and test files are brand new
    monkeypatch.setattr("umseitig.storage.cleanup.RECENT_SECONDS", -60)


def test_delete_removes_an_unreferenced_envelope(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album, SHA)
    side_id, source_id = envelope.id, envelope.source_file_id
    original = write(settings, original_relpath(SHA, "jpg"))
    previews = [write(settings, p) for p in preview_relpaths(envelope.id, 0).values()]
    db.commit()
    assert editor.delete(f"/api/v1/albums/{album.id}").status_code == 204
    db.expire_all()
    assert db.get(PhotoSide, side_id) is None
    assert db.get(SourceFile, source_id) is None
    assert not original.exists()
    assert not any(p.exists() for p in previews)


def test_delete_keeps_a_shared_original(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album, SHA)
    twin = make_source(db)
    twin.sha256 = SHA
    original = write(settings, original_relpath(SHA, "jpg"))
    side_id, twin_id, source_id = envelope.id, twin.id, envelope.source_file_id
    db.commit()
    assert editor.delete(f"/api/v1/albums/{album.id}").status_code == 204
    db.expire_all()
    assert db.get(PhotoSide, side_id) is None
    assert db.get(SourceFile, source_id) is None
    assert db.get(SourceFile, twin_id) is not None
    assert original.exists()


def test_delete_keeps_a_source_file_another_side_uses(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album, SHA)
    page = make_side(db.get_one(SourceFile, envelope.source_file_id), page_index=1)
    db.add(page)
    original = write(settings, original_relpath(SHA, "jpg"))
    db.flush()
    side_id, page_id, source_id = envelope.id, page.id, page.source_file_id
    db.commit()
    assert editor.delete(f"/api/v1/albums/{album.id}").status_code == 204
    db.expire_all()
    assert db.get(PhotoSide, side_id) is None
    assert db.get(PhotoSide, page_id) is not None
    assert db.get(SourceFile, source_id) is not None
    assert original.exists()


def album_changes(db: Session, photo: Photo) -> list[ChangeLog]:
    return list(
        db.scalars(
            select(ChangeLog).where(ChangeLog.photo_id == photo.id, ChangeLog.field == "albums")
        )
    )


def test_add_and_remove_photos_log_and_bump(
    editor: TestClient, db: Session, make_user: Callable[..., User]
) -> None:
    album = add_album(db)
    first, _ = add_photo(db)
    second, _ = add_photo(db)
    already, _ = add_photo(db, album)
    db.commit()
    url = f"/api/v1/albums/{album.id}/photos"
    ids = [str(first.id), str(second.id), str(already.id)]
    assert editor.post(url, json={"photo_ids": ids}).json() == {"changed": 2}
    db.expire_all()
    positions = {
        row.photo_id: row.position
        for row in db.scalars(select(AlbumPhoto).where(AlbumPhoto.album_id == album.id))
    }
    assert positions[already.id] == 0
    assert sorted(positions[p.id] for p in (first, second)) == [1, 2]
    assert [p.version for p in (first, second, already)] == [2, 2, 1]
    [change] = album_changes(db, first)
    assert (change.old_value, change.new_value) == ([], [str(album.id)])
    assert change.batch_id is not None
    assert album_changes(db, already) == []
    assert editor.post(url, json={"photo_ids": ids}).json() == {"changed": 0}
    assert editor.request(
        "DELETE", url, json={"photo_ids": [str(first.id), str(second.id)]}
    ).json() == {"changed": 2}
    db.expire_all()
    assert [p.version for p in (first, second)] == [3, 3]
    assert field_value(first, "albums") == []
    assert [(c.old_value, c.new_value) for c in album_changes(db, first)][-1] == (
        [str(album.id)],
        [],
    )


def test_unknown_or_trashed_photo_changes_nothing(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    ok, _ = add_photo(db)
    trashed, _ = add_photo(db, deleted=True)
    hidden, _ = add_photo(db, visible=False)
    db.commit()
    url = f"/api/v1/albums/{album.id}/photos"
    for bad in (uuid.uuid4(), trashed.id, hidden.id):
        response = editor.post(url, json={"photo_ids": [str(ok.id), str(bad)]})
        assert response.status_code == 404
    assert (
        editor.post(f"/api/v1/albums/{uuid.uuid4()}/photos", json={"photo_ids": []}).status_code
        == 404
    )
    db.expire_all()
    assert db.scalars(select(AlbumPhoto)).all() == []
    assert ok.version == 1


def test_cover_is_cleared_when_its_photo_leaves(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    leaving, leaving_front = add_photo(db, album)
    _, staying_front = add_photo(db, album)
    album.cover_side_id = leaving_front.id
    db.commit()
    url = f"/api/v1/albums/{album.id}/photos"
    editor.request("DELETE", url, json={"photo_ids": [str(leaving.id)]})
    db.expire_all()
    assert album.cover_side_id is None
    assert album.version == 2
    album.cover_side_id = staying_front.id
    db.commit()
    editor.request("DELETE", url, json={"photo_ids": [str(leaving.id)]})
    db.expire_all()
    assert album.cover_side_id == staying_front.id
    assert album.version == 2


def test_viewer_reads_and_editor_writes(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    album = add_album(db)
    db.commit()
    login_as("viewer")
    assert client.get("/api/v1/albums").status_code == 200
    assert client.get(f"/api/v1/albums/{album.id}").status_code == 200
    assert client.post("/api/v1/albums", json={"name": "x"}).status_code == 403
    assert client.patch(f"/api/v1/albums/{album.id}", json={"version": 1}).status_code == 403
    assert client.delete(f"/api/v1/albums/{album.id}").status_code == 403
    assert (
        client.post(f"/api/v1/albums/{album.id}/photos", json={"photo_ids": []}).status_code == 403
    )


def test_delete_logs_and_bumps_every_member(editor: TestClient, db: Session) -> None:
    album, other = add_album(db), add_album(db, "Other")
    both, _ = add_photo(db, album)
    db.add(AlbumPhoto(album_id=other.id, photo_id=both.id, position=0))
    trashed, _ = add_photo(db, album, deleted=True)
    outsider, _ = add_photo(db, other)
    album_id, other_id = str(album.id), str(other.id)
    db.commit()
    assert editor.delete(f"/api/v1/albums/{album_id}").status_code == 204
    db.expire_all()
    assert [p.version for p in (both, trashed, outsider)] == [2, 2, 1]
    [first] = album_changes(db, both)
    [second] = album_changes(db, trashed)
    assert (first.old_value, first.new_value) == (sorted([album_id, other_id]), [other_id])
    assert (second.old_value, second.new_value) == ([album_id], [])
    assert first.batch_id is not None
    assert first.batch_id == second.batch_id
    assert album_changes(db, outsider) == []


def test_delete_drops_queued_render_jobs_of_the_envelope(editor: TestClient, db: Session) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album)
    _, front = add_photo(db, album)
    for side in (envelope, front):
        key = f"preview:{side.id}:0"
        enqueue(
            db,
            "previews.render",
            {"side_id": str(side.id)},
            priority=Priority.PREVIEW,
            dedupe_key=key,
        )
    kept = f"preview:{front.id}:0"
    db.commit()
    assert editor.delete(f"/api/v1/albums/{album.id}").status_code == 204
    db.expire_all()
    assert list(db.scalars(select(Job.dedupe_key))) == [kept]


@pytest.mark.parametrize(("removed", "kept"), [(None, True), (datetime.now(UTC), False)])
def test_delete_keeps_a_folder_file_the_watcher_still_sees(
    editor: TestClient, db: Session, settings: Settings, removed: datetime | None, kept: bool
) -> None:
    album = add_album(db)
    envelope = add_envelope(db, album, SHA)
    source = db.get_one(SourceFile, envelope.source_file_id)
    source.channel, source.source_removed_at = "folder", removed
    original = write(settings, original_relpath(SHA, "jpg"))
    source_id = source.id
    db.commit()
    assert editor.delete(f"/api/v1/albums/{album.id}").status_code == 204
    db.expire_all()
    assert (db.get(SourceFile, source_id) is not None) is kept
    assert original.exists() is kept


def statements(client: TestClient, method: str, url: str) -> list[str]:
    """The SQL one request runs; skips on SQLite, where FOR UPDATE is not emitted."""
    engine = cast(FastAPI, client.app).state.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("row locks are PostgreSQL only")
    seen: list[str] = []

    def record(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.request(method, url).status_code == 204
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return seen


def assert_locked_before(seen: list[str], parent: str, links: str) -> None:
    locked = next(
        i for i, s in enumerate(seen) if parent in s and s.rstrip().endswith("FOR UPDATE")
    )
    read = next(i for i, s in enumerate(seen) if links in s and "SELECT" in s)
    assert locked < read


def test_delete_locks_the_album_row_before_reading_its_members(
    editor: TestClient, db: Session
) -> None:
    album = add_album(db)
    add_photo(db, album)
    db.commit()
    seen = statements(editor, "DELETE", f"/api/v1/albums/{album.id}")
    assert_locked_before(seen, "FROM album ", "FROM album_photo")
