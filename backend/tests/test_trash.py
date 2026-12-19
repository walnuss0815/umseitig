import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session

from tests.test_check import act, seed, side
from tests.test_import_models import make_side, make_source
from tests.test_queue import run_until
from umseitig.config import Settings
from umseitig.imports.sessions import switch_mode
from umseitig.jobs.queue import Priority, enqueue
from umseitig.library import trash, trash_routes
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    ImportLoad,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    Tag,
    User,
)
from umseitig.storage.originals import original_relpath
from umseitig.storage.previews import preview_relpaths

# the files are created now, so the clock of the purge runs ahead of them
CLOCK = datetime.now(UTC) + timedelta(days=90)
OLD = CLOCK - timedelta(days=31)
YOUNG = CLOCK - timedelta(days=29)


def put(data_dir: Path, relpath: str) -> Path:
    path = data_dir / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def trashed(
    db: Session,
    data_dir: Path,
    at: datetime,
    *,
    sha256: str | None = None,
    user: User | None = None,
    front: bool = True,
) -> Photo:
    """A trashed photo; with `front` its front and back sides have an original and previews."""
    photo = Photo(deleted_at=at, deleted_by=user.id if user else None, visible=True)
    db.add(photo)
    db.flush()
    if front:
        for kind in ("front", "back"):
            source = make_source(db)
            source.sha256 = sha256 if kind == "front" and sha256 else uuid.uuid4().hex * 2
            row = make_side(source, kind=kind, photo_id=photo.id)
            db.add(row)
            db.flush()
            put(data_dir, original_relpath(source.sha256, "jpg"))
            put(data_dir, preview_relpaths(row.id, 0)["400"])
    db.commit()
    return photo


def live_photo(db: Session, settings: Settings) -> Photo:
    photo = trashed(db, settings.data_dir, YOUNG)
    photo.deleted_at = None
    db.commit()
    return photo


def discarded(db: Session, data_dir: Path, at: datetime) -> PhotoSide:
    source = make_source(db)
    source.sha256 = uuid.uuid4().hex * 2
    row = make_side(source, discarded_at=at)
    db.add(row)
    db.flush()
    put(data_dir, original_relpath(source.sha256, "jpg"))
    put(data_dir, preview_relpaths(row.id, 0)["400"])
    db.commit()
    return row


def count(db: Session, model: Any) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


def front_of(db: Session, photo: Photo) -> PhotoSide:
    return db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "front")
    ).one()


@pytest.fixture
def editor(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def test_list_shows_trashed_photos_and_discarded_sides(
    editor: TestClient, db: Session, settings: Settings, make_user: Callable[..., User]
) -> None:
    anna = make_user("editor", username="anna")
    ago = datetime.now(UTC) - timedelta(days=10, hours=1)
    photo = trashed(db, settings.data_dir, ago, user=anna)
    trashed(db, settings.data_dir, ago, front=False)  # left by an import discard: hidden
    live = Photo(visible=True)
    db.add(live)
    gone = discarded(db, settings.data_dir, datetime.now(UTC) - timedelta(days=29, hours=1))
    db.commit()

    data = editor.get("/api/v1/trash").json()
    (listed,) = data["photos"]
    front = front_of(db, photo)
    assert listed["photo_id"] == str(photo.id)
    assert listed["side_id"] == str(front.id)
    assert listed["edit_version"] == 0
    assert listed["deleted_by"] == "Editor"
    assert listed["days_left"] == 20
    (listed_side,) = data["sides"]
    assert listed_side["side_id"] == str(gone.id)
    assert listed_side["days_left"] == 1
    assert listed_side["session_id"] is None


def test_restore_photo(editor: TestClient, db: Session, settings: Settings) -> None:
    photo = trashed(db, settings.data_dir, YOUNG)
    response = editor.post("/api/v1/trash/restore", json={"photo_ids": [str(photo.id)]})
    assert response.status_code == 200
    db.refresh(photo)
    assert photo.deleted_at is None and photo.deleted_by is None
    assert photo.version == 2
    assert editor.get("/api/v1/trash").json() == {"photos": [], "sides": []}


def test_restore_is_all_or_nothing(editor: TestClient, db: Session, settings: Settings) -> None:
    photo = trashed(db, settings.data_dir, YOUNG)
    live = live_photo(db, settings)
    unknown = uuid.uuid4()

    response = editor.post(
        "/api/v1/trash/restore", json={"photo_ids": [str(photo.id), str(unknown)]}
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found", "photo_ids": [str(unknown)], "side_ids": []}
    response = editor.post(
        "/api/v1/trash/restore", json={"photo_ids": [str(photo.id), str(live.id)]}
    )
    assert response.status_code == 409
    assert response.json() == {
        "detail": "not_in_trash",
        "photo_ids": [str(live.id)],
        "side_ids": [],
    }
    db.refresh(photo)
    assert photo.deleted_at is not None


def test_restore_names_refused_sides_as_side_ids(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    gone = discarded(db, settings.data_dir, YOUNG)
    live = discarded(db, settings.data_dir, YOUNG)
    live.discarded_at = None
    db.commit()
    unknown = uuid.uuid4()

    response = editor.post("/api/v1/trash/restore", json={"side_ids": [str(gone.id), str(unknown)]})
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found", "photo_ids": [], "side_ids": [str(unknown)]}
    response = editor.post("/api/v1/trash/restore", json={"side_ids": [str(gone.id), str(live.id)]})
    assert response.status_code == 409
    assert response.json() == {
        "detail": "not_in_trash",
        "photo_ids": [],
        "side_ids": [str(live.id)],
    }


def test_front_less_deleted_photo_cannot_be_restored(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    photo = trashed(db, settings.data_dir, YOUNG, front=False)
    response = editor.post("/api/v1/trash/restore", json={"photo_ids": [str(photo.id)]})
    assert response.status_code == 404


def test_restore_discarded_side_pairs_it_again(
    editor: TestClient, db: Session, make_user: Callable[..., User]
) -> None:
    session = seed(db, make_user("editor", username="anna"), ["a", "b", "c"])
    assert editor.post("/api/v1/pairs/discard", json=act(db, "a")).status_code == 200
    assert side(db, "a").discarded_at is not None
    listed = editor.get("/api/v1/trash").json()
    assert [s["session_id"] for s in listed["sides"]] == [str(session.id)]

    response = editor.post("/api/v1/trash/restore", json={"side_ids": [str(side(db, "a").id)]})
    assert response.status_code == 200
    a, b, c = side(db, "a"), side(db, "b"), side(db, "c")
    assert a.discarded_at is None and a.discarded_by is None
    assert (a.kind, b.kind, c.kind) == ("front", "back", "back")
    assert a.photo_id == b.photo_id is not None and c.photo_id is None
    assert editor.get("/api/v1/trash").json()["sides"] == []


def test_restore_in_a_closed_session_makes_a_photo(
    editor: TestClient, db: Session, make_user: Callable[..., User]
) -> None:
    session = seed(db, make_user("editor", username="anna"), ["a", "b"], mode="fronts_only")
    assert editor.post("/api/v1/pairs/discard", json=act(db, "a")).status_code == 200
    db.refresh(session)
    assert session.state == "closed"

    editor.post("/api/v1/trash/restore", json={"side_ids": [str(side(db, "a").id)]})
    a = side(db, "a")
    photo = db.get_one(Photo, a.photo_id)
    assert (a.kind, a.discarded_at) == ("front", None)
    assert photo.visible and photo.deleted_at is None
    assert db.scalar(select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo.id)) == (
        session.album_id
    )


def test_restore_loose_side_makes_a_photo(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    row = discarded(db, settings.data_dir, YOUNG)
    editor.post("/api/v1/trash/restore", json={"side_ids": [str(row.id)]})
    db.refresh(row)
    assert row.kind == "front" and row.photo_id is not None and row.discarded_at is None
    assert db.get_one(Photo, row.photo_id).visible


def test_delete_for_good_is_admin_only(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = trashed(db, settings.data_dir, YOUNG)
    row = discarded(db, settings.data_dir, YOUNG)
    photo_id, row_id = photo.id, row.id
    body = {"photo_ids": [str(photo_id)], "side_ids": [str(row_id)]}
    login_as("editor")
    assert client.post("/api/v1/trash/delete", json=body).status_code == 403
    assert db.get(Photo, photo_id) is not None

    login_as("admin")
    monkeypatch.setattr(trash_routes, "utcnow", lambda: CLOCK)  # the files are younger than an hour
    assert client.post("/api/v1/trash/delete", json=body).status_code == 200
    db.expire_all()
    assert db.get(Photo, photo_id) is None and db.get(PhotoSide, row_id) is None
    assert not list((settings.data_dir / "originals").rglob("*.jpg"))
    assert not list((settings.data_dir / "previews").rglob("*.webp"))


def test_delete_for_good_refuses_what_is_not_trashed(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    live = live_photo(db, settings)
    login_as("admin")
    response = client.post("/api/v1/trash/delete", json={"photo_ids": [str(live.id)]})
    assert (response.status_code, response.json()["detail"]) == (409, "not_in_trash")
    assert db.get(Photo, live.id) is not None


def test_purge_removes_old_and_keeps_young(db: Session, settings: Settings) -> None:
    old = trashed(db, settings.data_dir, OLD)
    young = trashed(db, settings.data_dir, YOUNG)
    old_side = discarded(db, settings.data_dir, OLD)
    young_side = discarded(db, settings.data_dir, YOUNG)
    bare = trashed(db, settings.data_dir, OLD, front=False)

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert db.get(Photo, old.id) is None and db.get(PhotoSide, old_side.id) is None
    assert db.get(Photo, bare.id) is None
    assert db.get(Photo, young.id) is not None and db.get(PhotoSide, young_side.id) is not None
    # what stays: the young photo's front and back and the young discarded side
    assert count(db, Photo) == 1 and count(db, PhotoSide) == 3 and count(db, SourceFile) == 3
    assert len(list((settings.data_dir / "originals").rglob("*.jpg"))) == 3
    assert len(list((settings.data_dir / "previews").rglob("*.webp"))) == 3


def test_purge_removes_dependent_rows(db: Session, settings: Settings) -> None:
    photo = trashed(db, settings.data_dir, OLD)
    front = front_of(db, photo)
    album = Album(name="a", cover_side_id=front.id)
    tag = Tag(name="Beach", name_key="beach")
    db.add_all([album, tag])
    db.flush()
    db.add_all(
        [
            AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0),
            PhotoTag(photo_id=photo.id, tag_id=tag.id),
            ChangeLog(photo_id=photo.id, field="caption", old_value=None, new_value="x"),
        ]
    )
    db.commit()

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert [count(db, m) for m in (Photo, PhotoSide, AlbumPhoto, PhotoTag, ChangeLog)] == [0] * 5
    assert count(db, Tag) == 1
    cleared = db.get_one(Album, album.id)
    assert cleared.cover_side_id is None
    assert cleared.version == 2


def test_purge_keeps_an_original_that_is_shared(db: Session, settings: Settings) -> None:
    shared = "ab" * 32
    old = trashed(db, settings.data_dir, OLD, sha256=shared)
    young = trashed(db, settings.data_dir, YOUNG, sha256=shared)
    kept = settings.data_dir / original_relpath(shared, "jpg")

    trash.purge_expired(db, settings.data_dir, CLOCK)

    assert db.get(Photo, old.id) is None
    assert kept.exists()
    assert front_of(db, young).source_file_id is not None
    # the discarded side shares its file with a live side of the same file too
    other = db.scalars(select(SourceFile).where(SourceFile.sha256 == shared)).one()
    row = make_side(other, page_index=1, discarded_at=OLD)
    db.add(row)
    db.commit()
    trash.purge_expired(db, settings.data_dir, CLOCK)
    assert db.get(PhotoSide, row.id) is None
    assert db.get(SourceFile, other.id) is not None and kept.exists()


@pytest.mark.parametrize(("removed", "kept"), [(None, True), (OLD, False)])
def test_purge_keeps_a_folder_file_the_watcher_still_sees(
    db: Session, settings: Settings, removed: datetime | None, kept: bool
) -> None:
    row = discarded(db, settings.data_dir, OLD)
    source = db.get_one(SourceFile, row.source_file_id)
    source.channel, source.source_removed_at = "folder", removed
    db.commit()
    source_id, row_id = source.id, row.id

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert db.get(PhotoSide, row_id) is None
    assert (db.get(SourceFile, source_id) is not None) is kept
    assert len(list((settings.data_dir / "originals").rglob("*.jpg"))) == int(kept)


def test_purge_drops_queued_render_jobs_of_purged_sides(db: Session, settings: Settings) -> None:
    old = trashed(db, settings.data_dir, OLD)
    young = trashed(db, settings.data_dir, YOUNG)
    for photo in (old, young):
        enqueue(
            db,
            "previews.render",
            {"side_id": str(front_of(db, photo).id), "edit_version": 0},
            priority=Priority.PREVIEW,
        )
    db.commit()

    trash.purge_expired(db, settings.data_dir, CLOCK)

    payloads = [j.payload["side_id"] for j in db.scalars(select(Job))]
    assert payloads == [str(front_of(db, young).id)]


def test_purge_job_reschedules_itself_once(engine: Engine, settings: Settings, db: Session) -> None:
    def next_runs() -> list[datetime]:
        db.expire_all()
        jobs = db.scalars(select(Job).where(Job.type == "trash.purge", Job.run_after > CLOCK))
        return [j.run_after for j in jobs]

    trash.run_purge(engine, settings.data_dir, CLOCK)
    trash.run_purge(engine, settings.data_dir, CLOCK)
    assert next_runs() == [CLOCK + timedelta(days=1)]

    trash.schedule(db, CLOCK)  # a restart: one run now, and it finds the next one waiting
    db.commit()
    trash.run_purge(engine, settings.data_dir, CLOCK)
    assert next_runs() == [CLOCK + timedelta(days=1)]


def test_purge_job_runs_the_purge(engine: Engine, settings: Settings, db: Session) -> None:
    old = trashed(db, settings.data_dir, OLD).id
    trash.run_purge(engine, settings.data_dir, CLOCK)
    db.expire_all()
    assert db.get(Photo, old) is None


def test_schedule_at_start_does_not_duplicate(db: Session) -> None:
    for _ in range(2):
        trash.schedule(db, CLOCK)
        db.commit()
    assert count(db, Job) == 1


def test_worker_queues_the_purge_at_start(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trash, "get_settings", lambda: settings)

    def states() -> list[str]:
        db.expire_all()
        return sorted(db.scalars(select(Job.state).where(Job.type == "trash.purge")))

    run_until(settings, lambda: states() == ["done", "queued"])


def test_delete_for_good_leaves_a_fresh_original_to_the_sweep(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    live_photo(db, settings)
    gone = trashed(db, settings.data_dir, YOUNG).id
    stray = put(settings.data_dir, "originals/ab/cd/not-a-digest.txt")
    login_as("admin")
    assert client.post("/api/v1/trash/delete", json={"photo_ids": [str(gone)]}).status_code == 200
    originals = settings.data_dir / "originals"
    assert len(list(originals.rglob("*.jpg"))) == 4  # the deleted photo's two are too fresh

    trash.purge_expired(db, settings.data_dir, CLOCK)

    assert len(list(originals.rglob("*.jpg"))) == 2  # the live photo's stay
    assert stray.exists()


def test_purge_checks_the_age_again_under_the_lock(db: Session, settings: Settings) -> None:
    photo = trashed(db, settings.data_dir, YOUNG)  # restored and trashed again since the look
    row = discarded(db, settings.data_dir, YOUNG)
    cutoff = CLOCK - trash.RETENTION
    trash.purge(db, settings.data_dir, CLOCK, [photo.id], [row.id], cutoff=cutoff)
    assert db.get(Photo, photo.id) is not None and db.get(PhotoSide, row.id) is not None
    photo.deleted_at = row.discarded_at = OLD
    db.commit()
    trash.purge(db, settings.data_dir, CLOCK, [photo.id], [row.id], cutoff=cutoff)
    db.expire_all()
    assert count(db, Photo) == 0 and count(db, PhotoSide) == 0


def test_purge_locks_albums_before_photos(db: Session, engine: Engine, settings: Settings) -> None:
    photo = trashed(db, settings.data_dir, OLD)
    album = Album(name="a")
    db.add(album)
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    db.commit()
    seen: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *a: seen.append(a[2]))

    trash.purge_expired(db, settings.data_dir, CLOCK)

    assert first_lock(seen, "album") < first_lock(seen, "photo")
    assert first_lock(seen, "album") < next(
        i for i, q in enumerate(seen) if "DELETE FROM album_photo" in q
    )


def first_lock(seen: list[str], table: str) -> int:
    write = rf"^(UPDATE {table} SET|SELECT [^;]*?FROM {table}\s+WHERE[^;]*FOR UPDATE)"
    return next(i for i, sql in enumerate(seen) if re.match(write, sql, re.S))


def test_delete_for_good_locks_albums_before_photos(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    photo = trashed(db, settings.data_dir, YOUNG)
    album = Album(name="a")
    db.add(album)
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    db.commit()
    login_as("admin")
    seen: list[str] = []
    event.listen(client.app.state.engine, "before_cursor_execute", lambda *a: seen.append(a[2]))  # type: ignore[attr-defined]

    response = client.post("/api/v1/trash/delete", json={"photo_ids": [str(photo.id)]})

    assert response.status_code == 200
    assert first_lock(seen, "album") < first_lock(seen, "photo")


def test_purge_bumps_only_the_albums_whose_cover_it_clears(db: Session, settings: Settings) -> None:
    gone, kept = trashed(db, settings.data_dir, OLD), live_photo(db, settings)
    covered = Album(name="covered", cover_side_id=front_of(db, gone).id)
    other = Album(name="other", cover_side_id=front_of(db, kept).id)
    db.add_all([covered, other])
    db.commit()
    assert (covered.version, other.version) == (1, 1)

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert (covered.cover_side_id, covered.version) == (None, 2)
    assert (other.cover_side_id is not None, other.version) == (True, 1)


def test_a_failing_batch_does_not_stop_the_others(
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    for _ in range(3):
        trashed(db, settings.data_dir, OLD)
    real = trash.purge
    calls: list[int] = []

    def flaky(*args: Any, **kwargs: Any) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        real(*args, **kwargs)

    monkeypatch.setattr(trash, "BATCH", 1)
    monkeypatch.setattr(trash, "purge", flaky)
    with caplog.at_level(logging.ERROR):
        trash.purge_expired(db, settings.data_dir, CLOCK)
    assert len(calls) == 3
    assert count(db, Photo) == 1
    assert "boom" in caplog.text


def test_import_reset_deletes_what_hidden_photos_collected(
    db: Session, make_user: Callable[..., User]
) -> None:
    owner = make_user("editor", username="anna")
    session = seed(db, owner, ["a", "b", "c"])
    photo_id = db.get_one(Photo, side(db, "a").photo_id).id
    tag = Tag(name="Beach", name_key="beach")
    db.add(tag)
    db.flush()
    db.add_all(
        [
            PhotoTag(photo_id=photo_id, tag_id=tag.id),
            ChangeLog(photo_id=photo_id, field="caption", old_value=None, new_value="x"),
        ]
    )
    db.commit()
    switch_mode(db, session.id, "fronts_only", owner)
    db.commit()
    assert count(db, PhotoTag) == 0 and count(db, ChangeLog) == 0
    assert db.get(Photo, photo_id) is None


def test_restore_in_an_open_session_withdraws_the_confirmation(
    editor: TestClient, db: Session, make_user: Callable[..., User]
) -> None:
    session = seed(db, make_user("editor", username="anna"), ["a", "b", "c", "d"])
    session.state = "checking"
    db.commit()
    assert editor.post("/api/v1/pairs/discard", json=act(db, "a")).status_code == 200
    load = db.get_one(ImportLoad, (session.id, 1))
    load.confirmed_by, load.confirmed_at = session.user_id, CLOCK
    db.commit()

    response = editor.post("/api/v1/trash/restore", json={"side_ids": [str(side(db, "a").id)]})

    assert response.status_code == 200
    db.expire_all()
    assert db.get_one(ImportLoad, (session.id, 1)).confirmed_at is None
    assert db.get_one(ImportSession, session.id).state == "closed"
    assert [side(db, n).kind for n in "abcd"] == ["front", "back", "front", "back"]
    assert all(p.visible for p in db.scalars(select(Photo)))


def test_purge_keeps_a_file_that_still_holds_an_envelope_page(
    db: Session, settings: Settings
) -> None:
    source = make_source(db)
    source.sha256 = "ab" * 32
    envelope = make_side(source, 0, kind="envelope")
    row = make_side(source, 1, discarded_at=OLD)
    db.add_all([envelope, row])
    kept = put(settings.data_dir, original_relpath(source.sha256, "jpg"))
    db.commit()
    row_id, envelope_id, source_id = row.id, envelope.id, source.id

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert db.get(PhotoSide, row_id) is None
    assert db.get(PhotoSide, envelope_id) is not None and db.get(SourceFile, source_id) is not None
    assert kept.exists()


def test_admin_deletes_a_discarded_side_of_a_session_in_the_check(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    make_user: Callable[..., User],
) -> None:
    session = seed(db, make_user("editor", username="anna"), ["a", "b", "c"])
    api = login_as("admin")
    assert api.post("/api/v1/pairs/discard", json=act(db, "a")).status_code == 200
    discarded_id = side(db, "a").id

    body = {"side_ids": [str(discarded_id)]}
    assert api.post("/api/v1/trash/delete", json=body).status_code == 200

    db.expire_all()
    assert db.get(PhotoSide, discarded_id) is None
    assert db.get_one(ImportSession, session.id).state == "checking"
    assert api.get(f"/api/v1/sessions/{session.id}").status_code == 200
    assert api.get("/api/v1/import/check").status_code == 200
    assert {s.kind for n in "bc" for s in [side(db, n)]} == {"back"}
