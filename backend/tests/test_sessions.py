import shutil
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.modelhelpers import add_reader
from umseitig.config import Settings
from umseitig.imports import sessions
from umseitig.imports.folders import ERROR_CODES, error_code, folder_error_code
from umseitig.imports.importer import import_path
from umseitig.imports.pairing import Warning
from umseitig.imports.schemas import ErrorCode
from umseitig.imports.sessions import (
    run_pairing_job,
    session_out,
    update_session,
    update_unsessioned,
)
from umseitig.imports.watcher import _first_sighting
from umseitig.jobs.queue import RetryLater
from umseitig.models import (
    Album,
    AlbumPhoto,
    AppSetting,
    ImportLoad,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    SourceFile,
    User,
)
from umseitig.storage.previews import preview_relpaths

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
PAUSE = timedelta(seconds=60)
SOON = T0 + timedelta(seconds=1)
LATER = T0 + timedelta(minutes=10)
START = {"album_name": "Holiday", "pairing_mode": "two_page", "expects_envelope": False}


class Scene:
    def __init__(self, settings: Settings, engine: Engine, db: Session, photos: Any) -> None:
        self.settings, self.engine, self.db, self.photos = settings, engine, db, photos
        self.count = 0

    def session(
        self,
        user: User,
        mode: str = "two_page",
        *,
        envelope: bool = False,
        album: Album | None = None,
        state: str = "active",
    ) -> ImportSession:
        album = album or Album(name=f"album of {user.username}")
        self.db.add(album)
        self.db.flush()
        session = ImportSession(
            user_id=user.id,
            album_id=album.id,
            kind="folder",
            pairing_mode=mode,
            expects_envelope=envelope,
            state=state,
        )
        self.db.add(session)
        self.db.commit()
        return session

    def file(
        self,
        session: ImportSession | None,
        source: Path,
        name: str,
        seen: datetime,
        *,
        user: User | None = None,
        state: str = "imported",
    ) -> SourceFile:
        path = self.settings.import_dir / f"{self.count}-{name}"
        self.count += 1
        shutil.copy(source, path)
        stat = path.stat()
        row = SourceFile(
            session_id=session.id if session else None,
            imported_by=user.id if user else None,
            channel="folder",
            original_name=name,
            source_path=str(path),
            source_size=stat.st_size,
            source_mtime=stat.st_mtime,
            state="ready",
            first_seen_at=seen,
            last_change_at=seen,
        )
        self.db.add(row)
        self.db.commit()
        if state == "imported":
            import_path(
                self.engine, self.settings, row.id, path, delete_source=True, enqueue_pairing=False
            )
        elif state == "failed":
            path.write_text("not an image")
            stat = path.stat()  # what the watcher would have seen of the finished file
            row.source_size, row.source_mtime = stat.st_size, stat.st_mtime
            self.db.commit()
            import_path(
                self.engine, self.settings, row.id, path, delete_source=True, enqueue_pairing=False
            )
        else:
            row.state = state
            self.db.commit()
        self.db.refresh(row)
        return row

    def update(self, session: ImportSession, now: datetime) -> datetime | None:
        self.db.commit()  # start from a fresh snapshot of what the importer wrote
        again = update_session(self.db, session.id, now, PAUSE)
        self.db.commit()
        self.db.refresh(session)
        return again

    def photos_of(self, session: ImportSession) -> list[Photo]:
        self.db.commit()  # end the read snapshot
        ids = select(PhotoSide.photo_id).where(
            PhotoSide.source_file_id.in_(
                select(SourceFile.id).where(SourceFile.session_id == session.id)
            ),
            PhotoSide.photo_id.is_not(None),
        )
        return list(self.db.scalars(select(Photo).where(Photo.id.in_(ids))))

    def side(self, file: SourceFile, page: int = 0) -> PhotoSide:
        self.db.commit()  # end the read snapshot
        return self.db.scalars(
            select(PhotoSide).where(
                PhotoSide.source_file_id == file.id, PhotoSide.page_index == page
            )
        ).one()

    def front_of(self, photo: Photo) -> PhotoSide:
        return self.db.scalars(
            select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "front")
        ).one()


@pytest.fixture
def scene(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> Scene:
    return Scene(settings, engine, db, test_photos)


@pytest.fixture
def editor(make_user: Callable[..., User]) -> User:
    return make_user("editor", username="anna")


def load_warnings(db: Session, session_id: UUID, number: int) -> list[Warning]:
    session = db.get_one(ImportSession, session_id)
    return sessions._warnings(session.pairing_mode, sessions.load_rows(db, session_id), number)


def codes(db: Session, session: ImportSession, number: int = 1) -> list[str]:
    return sorted(w.code for w in load_warnings(db, session.id, number))


def test_start_and_stop(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    login_as("editor")
    response = client.post("/api/v1/sessions", json=START)
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "active"
    assert body["kind"] == "folder"
    assert body["album"]["name"] == "Holiday"
    assert body["owner"]["display_name"] == "Editor"
    assert body["loads"] == [] and body["pending_files"] == 0 and body["folder_error"] is None
    assert body["folder_error_code"] is None

    assert client.post("/api/v1/sessions", json=START).json() == {"detail": "session_open"}
    assert client.get(f"/api/v1/sessions/{body['id']}").json()["id"] == body["id"]

    stopped = client.post(f"/api/v1/sessions/{body['id']}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["state"] == "stopping"
    assert stopped.json()["stopped_at"] is not None
    (job,) = db.scalars(select(Job).where(Job.type == "pairing.update"))
    assert job.payload == {"session_id": body["id"]}

    # a stopping session still counts as open, a finished one does not
    assert client.post("/api/v1/sessions", json=START).status_code == 409
    session = db.get_one(ImportSession, UUID(body["id"]))
    session.state = "closed"
    db.commit()
    assert client.post("/api/v1/sessions", json=START).status_code == 201


def test_start_validation(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    login_as("editor")
    started = client.post("/api/v1/sessions", json=START).json()
    album = started["album"]
    db.get_one(ImportSession, UUID(started["id"])).state = "closed"
    db.commit()
    for body in (
        {**START, "album_id": album["id"]},
        {k: v for k, v in START.items() if k != "album_name"},
        {**START, "album_name": "  "},
        {**START, "pairing_mode": "weird"},
    ):
        assert client.post("/api/v1/sessions", json=body).status_code == 422
    unknown = {**START, "album_name": None, "album_id": "0199a000-0000-7000-8000-000000000000"}
    assert client.post("/api/v1/sessions", json=unknown).status_code == 404


def test_existing_album_and_listing(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    login_as("editor")
    first = client.post("/api/v1/sessions", json={**START, "album_name": "Zoo"}).json()
    client.post(f"/api/v1/sessions/{first['id']}/stop")
    db.get_one(ImportSession, UUID(first["id"])).state = "closed"
    db.commit()
    second = client.post(
        "/api/v1/sessions", json={**START, "album_name": None, "album_id": first["album"]["id"]}
    ).json()
    assert second["album"] == first["album"]
    albums = client.post("/api/v1/sessions", json=START)  # 409: already open
    assert albums.status_code == 409

    assert [a["name"] for a in client.get("/api/v1/albums").json()] == ["Zoo"]
    listed = client.get("/api/v1/sessions").json()
    assert {s["id"] for s in listed} == {first["id"], second["id"]}
    (open_one,) = client.get("/api/v1/sessions?state=active,stopping,checking").json()
    assert open_one["id"] == second["id"]
    assert open_one["photo_count"] == 0 and open_one["warning_count"] == 0
    assert client.get("/api/v1/sessions?state=bogus").status_code == 422


def test_albums_sorted_and_import_status(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    login_as("editor")
    db.add_all([Album(name="b"), Album(name="a")])
    db.add(AppSetting(key="import_folder_errors", value={"import/editor": "not writable"}))
    db.commit()
    assert [a["name"] for a in client.get("/api/v1/albums").json()] == ["a", "b"]
    assert client.get("/api/v1/import/status").json() == {
        "folder_errors": {"import/editor": "not writable"},
        "folder_error_codes": {"import/editor": "not_writable"},
    }
    session = client.post("/api/v1/sessions", json=START).json()
    assert (session["folder_error"], session["folder_error_code"]) == (
        "not writable",
        "not_writable",
    )


def test_only_owner_or_admin_stops(
    client: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    owner = make_user("editor", username="owner")
    other = make_user("editor", username="other")
    admin = make_user("admin", username="boss")
    mine = ImportSession(
        user_id=owner.id, kind="folder", pairing_mode="two_page", expects_envelope=False
    )
    db.add(mine)
    db.commit()
    client.headers["X-Umseitig"] = "1"

    def stop_as(user: User) -> Any:
        login = {"username": user.username, "password": "password123"}
        assert client.post("/api/v1/auth/login", json=login).status_code == 200
        return client.post(f"/api/v1/sessions/{mine.id}/stop")

    response = stop_as(other)
    assert (response.status_code, response.json()) == (403, {"detail": "not_owner"})
    assert stop_as(admin).status_code == 200
    assert client.get(f"/api/v1/sessions/{UUID(int=1)}").status_code == 404


def test_two_users_two_albums(scene: Scene, make_user: Callable[..., User]) -> None:
    anna, ben = make_user("editor", username="anna"), make_user("editor", username="ben")
    one, two = scene.session(anna, "fronts_only"), scene.session(ben, "scan_order")
    fa = scene.file(one, scene.photos["front"][0], "a.jpg", T0, user=anna)
    fb = scene.file(two, scene.photos["front"][1], "b1.jpg", T0, user=ben)
    scene.file(two, scene.photos["back"][1], "b2.jpg", SOON, user=ben)
    scene.update(one, SOON)
    scene.update(two, SOON)
    (photo,) = scene.photos_of(one)
    assert photo.origin_album_id == one.album_id
    assert scene.front_of(photo).source_file_id == fa.id
    assert len(scene.photos_of(two)) == 1
    assert scene.front_of(scene.photos_of(two)[0]).source_file_id == fb.id
    assert one.album_id != two.album_id


def test_files_decide_the_session(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "fronts_only", state="stopping")
    scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    late = scene.file(session, scene.photos["front"][1], "b.jpg", SOON, user=editor, state="ready")
    outside = scene.file(None, scene.photos["front"][2], "c.jpg", SOON, user=editor)

    # a file seen before the stop but not imported yet keeps the session open
    assert scene.update(session, LATER) is not None
    assert session.state == "stopping"
    assert len(scene.photos_of(session)) == 1

    import_path(
        scene.engine,
        scene.settings,
        late.id,
        Path(late.source_path or ""),
        delete_source=True,
        enqueue_pairing=False,
    )
    assert scene.update(session, LATER) is None
    assert session.state == "closed"
    assert len(scene.photos_of(session)) == 2
    assert scene.db.get_one(SourceFile, outside.id).load_number is None


def test_loads_split_by_pause(scene: Scene, editor: User) -> None:
    session = scene.session(editor)
    start = [scene.photos["front"][0], scene.photos["back"][0]]
    files = [
        scene.file(session, start[0], "a1.jpg", T0, user=editor),
        scene.file(session, start[1], "a2.jpg", T0 + timedelta(seconds=30), user=editor),
        scene.file(
            session, scene.photos["front"][1], "b1.jpg", T0 + timedelta(seconds=200), user=editor
        ),
    ]
    scene.update(session, T0 + timedelta(seconds=210))
    assert [f.load_number for f in files] == [1, 1, 2]
    loads = scene.db.scalars(select(ImportLoad).order_by(ImportLoad.number)).all()
    assert [(n.number, n.closed_at is not None) for n in loads] == [(1, True), (2, False)]
    # the open load asks to be looked at again just after its pause
    assert scene.update(session, T0 + timedelta(seconds=210)) == T0 + timedelta(seconds=261)
    assert session.state == "active"


def test_open_load_is_recreated_closed_load_is_not(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order")
    first = scene.file(session, scene.photos["front"][0], "a1.jpg", T0, user=editor)
    scene.file(session, scene.photos["back"][0], "a2.jpg", T0 + timedelta(seconds=1), user=editor)
    scene.update(session, T0 + timedelta(seconds=2))
    (before,) = scene.photos_of(session)
    before_id = before.id

    scene.update(session, T0 + timedelta(seconds=3))
    (again,) = scene.photos_of(session)
    assert again.id != before_id  # recreated, the old row is gone
    assert scene.db.get(Photo, before_id) is None
    assert len(scene.db.scalars(select(AlbumPhoto)).all()) == 1

    scene.update(session, T0 + timedelta(seconds=100))  # pause passed: last rebuild, then closed
    (closed,) = scene.photos_of(session)
    closed_id = closed.id
    scene.update(session, T0 + timedelta(seconds=200))
    assert [p.id for p in scene.photos_of(session)] == [closed_id]
    assert scene.side(first).photo_id == closed_id


def test_album_positions_append_across_sessions(scene: Scene, editor: User) -> None:
    one = scene.session(editor, "fronts_only")
    album = scene.db.get_one(Album, one.album_id)
    for n in range(2):
        scene.file(
            one, scene.photos["front"][n], f"a{n}.jpg", T0 + timedelta(seconds=n), user=editor
        )
    scene.update(one, LATER)
    one.state = "closed"
    scene.db.commit()
    two = scene.session(editor, "fronts_only", album=album)
    scene.file(two, scene.photos["front"][2], "z.jpg", LATER, user=editor)
    scene.update(two, LATER + timedelta(seconds=1))
    positions = scene.db.scalars(select(AlbumPhoto.position).order_by(AlbumPhoto.position)).all()
    assert list(positions) == [0, 1, 2]


def test_scan_order_missing_back_goes_to_checking(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order", state="stopping")
    names = ["s1", "s2", "s3", "s4", "s5"]
    sources = [
        scene.photos["front"][0],
        scene.photos["back"][0],
        scene.photos["front"][1],
        scene.photos["back"][1],
        scene.photos["front"][2],
    ]
    files = [
        scene.file(session, src, f"{n}.jpg", T0 + timedelta(seconds=i), user=editor)
        for i, (src, n) in enumerate(zip(sources, names, strict=True))
    ]
    scene.update(session, LATER)
    assert session.state == "checking"
    photos = scene.photos_of(session)
    assert len(photos) == 2 and not any(p.visible for p in photos)
    leftover = scene.side(files[4])
    assert (leftover.kind, leftover.photo_id) == ("back", None)
    assert files[4].id not in {scene.front_of(p).source_file_id for p in photos}
    # the leftover is a photo scan, which is also why it looks wrong as a back
    assert codes(scene.db, session) == ["odd_count", "photo_like_back"]

    out = session_out(scene.db, session, scene.settings.data_dir)
    (load,) = out.loads
    assert [s.id for s in load.waiting_backs] == [leftover.id]
    assert len(load.pairs) == 2 and load.closed and not load.confirmed
    assert sorted(w.code for w in load.warnings) == ["odd_count", "photo_like_back"]


def test_confirmed_load_has_no_warnings(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order", state="stopping")
    scene.file(session, scene.photos["front"][0], "s1.jpg", T0, user=editor)
    scene.update(session, LATER)
    assert "odd_count" in codes(scene.db, session)
    load = scene.db.get_one(ImportLoad, (session.id, 1))
    load.confirmed_at = LATER
    scene.db.commit()
    assert load_warnings(scene.db, session.id, 1) == []


def test_clean_session_closes_and_shows_photos(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order")
    scene.file(session, scene.photos["front"][0], "s1.jpg", T0, user=editor)
    scene.file(session, scene.photos["back"][0], "s2.jpg", SOON, user=editor)
    scene.update(session, SOON)
    assert not scene.photos_of(session)[0].visible
    session.state = "stopping"
    scene.db.commit()
    assert scene.update(session, SOON) is None
    assert session.state == "closed"
    (photo,) = scene.photos_of(session)
    assert photo.visible
    assert (
        scene.side(
            scene.db.scalars(select(SourceFile).order_by(SourceFile.first_seen_at)).all()[1]
        ).kind
        == "back"
    )


def test_blank_front_and_photo_like_back_warn(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order", state="stopping")
    scene.file(session, scene.photos["blank_back"][0], "s1.jpg", T0, user=editor)
    scene.file(session, scene.photos["front"][1], "s2.jpg", SOON, user=editor)
    scene.update(session, LATER)
    assert session.state == "checking"
    assert codes(scene.db, session) == ["blank_front", "photo_like_back"]


def test_envelope_is_not_a_photo(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order", envelope=True, state="stopping")
    env = scene.file(session, scene.photos["back"][2], "a-envelope.jpg", T0, user=editor)
    scene.file(session, scene.photos["front"][0], "b1.jpg", SOON, user=editor)
    scene.file(session, scene.photos["back"][0], "b2.jpg", T0 + timedelta(seconds=2), user=editor)
    scene.update(session, LATER)
    side = scene.side(env)
    assert (side.kind, side.photo_id) == ("envelope", None)
    assert scene.db.get_one(Album, session.album_id).envelope_side_id == side.id
    assert len(scene.photos_of(session)) == 1
    assert session.state == "closed"
    out = session_out(scene.db, session, scene.settings.data_dir)
    assert [s.id for s in out.envelope] == [side.id]


def test_failed_file_warns(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "fronts_only", state="stopping")
    scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    bad = scene.file(session, scene.photos["front"][0], "b.jpg", SOON, user=editor, state="failed")
    scene.update(session, LATER)
    assert bad.state == "failed" and bad.load_number == 1
    assert session.state == "checking"
    (warning,) = load_warnings(scene.db, session.id, 1)
    assert (warning.code, warning.file_id) == ("failed_file", bad.id)
    out = session_out(scene.db, session, scene.settings.data_dir)
    assert [(f.id, f.error, f.code) for f in out.failed_files] == [
        (bad.id, bad.error, "unsupported_type")
    ]


def test_file_seen_while_the_session_closes_is_not_left_on_a_closed_session(
    scene: Scene, editor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = scene.session(editor, "fronts_only", state="stopping")
    scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    session.last_file_at = T0  # so the job has no reason to write the session row early
    scene.db.commit()
    folder = scene.settings.import_dir / "anna"
    folder.mkdir()
    newcomer = folder / "b.jpg"
    shutil.copy(scene.photos["front"][1], newcomer)
    errors: list[BaseException] = []

    def watcher_sees_it() -> None:
        try:
            with Session(scene.engine) as other:
                _first_sighting(
                    other, scene.settings, SOON, str(newcomer), newcomer.stat(), editor.id
                )
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=watcher_sees_it)
    real_load_rows = sessions.load_rows
    started = False

    def read_then_race(*args: Any, **kwargs: Any) -> Any:
        nonlocal started
        rows = real_load_rows(*args, **kwargs)
        if not started:  # the files _settle just read: the watcher's pass lands right here
            started = True
            thread.start()
            thread.join(1)  # it either finishes at once or waits for the session lock
        return rows

    monkeypatch.setattr(sessions, "load_rows", read_then_race)
    scene.update(session, LATER)
    thread.join(30)
    assert not errors
    (row,) = scene.db.scalars(select(SourceFile).where(SourceFile.original_name == "b.jpg"))
    scene.db.refresh(session)
    assert row.session_id is None or session.state != "closed"


@pytest.mark.parametrize("error", ["file disappeared", "file disappeared before import"])
def test_renamed_away_file_is_no_failure(scene: Scene, editor: User, error: str) -> None:
    # a scanner that writes a temp name and renames it leaves a row whose file is gone
    session = scene.session(editor, "fronts_only", state="stopping")
    scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    gone = scene.file(session, scene.photos["front"][0], "b.jpg", SOON, user=editor, state="failed")
    gone.error = error
    scene.db.commit()
    scene.update(session, LATER)
    assert session.state == "closed"
    assert load_warnings(scene.db, session.id, 1) == []


def test_unsessioned_files(scene: Scene) -> None:
    pages = scene.file(None, scene.photos["front"][0], "single.jpg", T0)
    update_unsessioned(scene.db, pages.id, LATER)
    scene.db.commit()
    (photo,) = scene.db.scalars(select(Photo)).all()
    assert photo.visible and photo.origin_album_id is None
    assert scene.db.scalars(select(PhotoSide.kind)).all() == ["front"]
    update_unsessioned(scene.db, pages.id, LATER)  # idempotent
    assert len(scene.db.scalars(select(Photo)).all()) == 1


def test_unsessioned_two_page_file(
    scene: Scene, tmp_path: Path, test_photos: dict[str, list[Path]]
) -> None:
    from PIL import Image

    tiff = tmp_path / "two.tif"
    first, second, third = (
        Image.open(p)
        for p in (test_photos["front"][0], test_photos["back"][0], test_photos["back"][1])
    )
    first.save(tiff, save_all=True, append_images=[second])
    row = scene.file(None, tiff, "two.tif", T0)
    update_unsessioned(scene.db, row.id, LATER)
    scene.db.commit()
    (photo,) = scene.db.scalars(select(Photo)).all()
    assert photo.visible
    assert sorted(scene.db.scalars(select(PhotoSide.kind)).all()) == ["back", "front"]

    three = tmp_path / "three.tif"
    first.save(three, save_all=True, append_images=[second, third])
    odd = scene.file(None, three, "three.tif", T0)
    update_unsessioned(scene.db, odd.id, LATER)
    scene.db.commit()
    hidden = scene.db.scalars(select(Photo).where(Photo.visible.is_(False))).all()
    assert len(hidden) == 1  # the odd third page waits as a back, the photo stays out of sight
    waiting = scene.db.scalars(
        select(PhotoSide).where(PhotoSide.source_file_id == odd.id, PhotoSide.photo_id.is_(None))
    ).all()
    assert [(s.kind, s.page_index) for s in waiting] == [("back", 2)]


def test_pairing_job_reschedules_and_catches_late_imports(
    scene: Scene, editor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = scene.session(editor, "fronts_only")
    now = datetime.now(UTC)
    scene.file(session, scene.photos["front"][0], "a.jpg", now, user=editor)
    late: dict[str, SourceFile] = {}
    real = sessions._fingerprint
    calls = 0
    updates = 0
    real_update = sessions.update_session

    def counted_update(*args: Any) -> Any:
        nonlocal updates
        updates += 1
        return real_update(*args)

    def fingerprint(db: Session, session_id: UUID) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:  # a file lands while the job runs; its pairing job is deduplicated away
            late["row"] = scene.file(
                session, scene.photos["front"][1], "b.jpg", now + timedelta(seconds=1), user=editor
            )
        return real(db, session_id)

    monkeypatch.setattr(sessions, "_fingerprint", fingerprint)
    monkeypatch.setattr(sessions, "update_session", counted_update)
    with pytest.raises(RetryLater) as retry:
        run_pairing_job(scene.engine, scene.settings, {"session_id": str(session.id)})
    assert updates == 2
    assert timedelta(seconds=30) < retry.value.delay <= PAUSE + timedelta(seconds=2)
    assert len(scene.photos_of(session)) == 2
    assert scene.db.get_one(SourceFile, late["row"].id).load_number == 1


def test_stop_during_the_last_look_keeps_a_job(
    scene: Scene, editor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = scene.session(editor, "fronts_only")
    old = datetime.now(UTC) - timedelta(minutes=10)
    scene.file(session, scene.photos["front"][0], "a.jpg", old, user=editor)
    real = sessions._fingerprint
    calls = 0

    def fingerprint(db: Session, session_id: UUID) -> Any:
        nonlocal calls
        calls += 1
        seen = real(db, session_id)
        if calls == 2:  # the stop commits after the job's last look and is deduplicated into it
            with Session(scene.engine) as other, other.begin():
                stopping = other.get_one(ImportSession, session_id)
                stopping.state = "stopping"
        return seen

    payload = {"session_id": str(session.id)}
    monkeypatch.setattr(sessions, "_fingerprint", fingerprint)
    with pytest.raises(RetryLater) as retry:
        run_pairing_job(scene.engine, scene.settings, payload)
    assert retry.value.delay == PAUSE
    monkeypatch.undo()

    run_pairing_job(scene.engine, scene.settings, payload)  # the job that stayed queued
    scene.db.commit()
    scene.db.refresh(session)
    assert session.state == "closed"
    assert all(p.visible for p in scene.photos_of(session))


def test_main_folder_error_is_nobody_s(scene: Scene, make_user: Callable[..., User]) -> None:
    named_import = make_user("editor", username="import")
    session = scene.session(named_import)
    scene.db.add(AppSetting(key="import_folder_errors", value={"import": "main folder broken"}))
    scene.db.commit()
    assert session_out(scene.db, session, scene.settings.data_dir).folder_error is None
    scene.db.get_one(AppSetting, "import_folder_errors").value = {"import/import": "own folder"}
    scene.db.commit()
    assert session_out(scene.db, session, scene.settings.data_dir).folder_error == "own folder"


def test_pairing_job_for_a_single_file(scene: Scene) -> None:
    row = scene.file(None, scene.photos["front"][0], "a.jpg", T0)
    run_pairing_job(scene.engine, scene.settings, {"source_file_id": str(row.id)})
    assert len(scene.db.scalars(select(Photo)).all()) == 1


def test_pull_forward_and_dedupe(scene: Scene, editor: User) -> None:
    session = scene.session(editor)
    sessions.enqueue_session_pairing(scene.db, session.id)
    job = scene.db.scalars(select(Job)).one()
    job.run_after = datetime.now(UTC) + timedelta(hours=1)
    scene.db.commit()
    sessions.enqueue_session_pairing(scene.db, session.id)
    scene.db.commit()
    scene.db.refresh(job)
    assert job.run_after <= datetime.now(UTC)
    assert len(scene.db.scalars(select(Job)).all()) == 1


def test_preview_urls_once_rendered(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "fronts_only")
    file = scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    scene.update(session, LATER)
    side = scene.side(file)
    out = session_out(scene.db, session, scene.settings.data_dir)
    shown = out.loads[0].pairs[0].front
    assert (shown.preview_400, shown.preview_2048) == (None, None)
    target = scene.settings.data_dir / preview_relpaths(side.id, side.edit_version)["400"]
    target.parent.mkdir(parents=True)
    target.write_bytes(b"x")
    shown = session_out(scene.db, session, scene.settings.data_dir).loads[0].pairs[0].front
    assert shown.preview_400 == f"/api/v1/sides/{side.id}/preview/400?v=0"
    assert shown.preview_2048 is None
    assert shown.file_name == "a.jpg"


def test_a_later_load_waits_for_an_earlier_one_to_close(scene: Scene, editor: User) -> None:
    session = scene.session(editor, "scan_order", envelope=True, state="stopping")
    env = scene.file(session, scene.photos["back"][2], "a-envelope.jpg", T0, user=editor)
    late = scene.file(session, scene.photos["front"][0], "b1.jpg", SOON, user=editor, state="ready")
    far = scene.file(
        session, scene.photos["front"][1], "c1.jpg", T0 + timedelta(seconds=300), user=editor
    )
    scene.update(session, LATER)
    closed = {n.number: n.closed_at is not None for n in scene.db.scalars(select(ImportLoad))}
    assert closed == {1: False, 2: False}  # load 2 may not close ahead of load 1

    import_path(
        scene.engine,
        scene.settings,
        late.id,
        Path(late.source_path or ""),
        delete_source=True,
        enqueue_pairing=False,
    )
    scene.update(session, LATER)
    assert [f.load_number for f in (env, late, far)] == [1, 1, 2]
    assert scene.side(env).kind == "envelope"
    assert scene.db.get_one(Album, session.album_id).envelope_side_id == scene.side(env).id
    closed = {n.number: n.closed_at is not None for n in scene.db.scalars(select(ImportLoad))}
    assert closed == {1: True, 2: True}


def test_poll_skips_a_pair_whose_photo_is_being_rebuilt(
    scene: Scene, editor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = scene.session(editor, "fronts_only")
    file = scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    scene.update(session, SOON)
    real = sessions.load_rows

    def stale(*args: Any, **kwargs: Any) -> Any:
        rows = real(*args, **kwargs)
        # the sides were read, then the pairing job replaced the photos before they were
        ghost = PhotoSide(
            id=UUID(int=7),
            source_file_id=file.id,
            page_index=1,
            kind="front",
            photo_id=UUID(int=8),
            edit_version=0,
        )
        return sessions.Rows(rows.files, [*rows.sides, ghost], rows.loads)

    monkeypatch.setattr(sessions, "load_rows", stale)
    out = session_out(scene.db, session, scene.settings.data_dir)
    assert [p.front.id for p in out.loads[0].pairs] == [scene.side(file).id]


def test_every_error_code_is_known_to_the_api() -> None:
    assert set(ERROR_CODES.values()) == set(get_args(ErrorCode))
    assert error_code("something raw: /secret") == "unreadable"


def test_folder_error_texts_with_a_strerror_still_map() -> None:
    assert folder_error_code("folder cannot be read") == "not_readable"
    assert folder_error_code("folder cannot be read: Permission denied") == "not_readable"
    assert folder_error_code("folder is not writable: Read-only file system") == "not_writable"


def test_unreadable_folder_has_its_own_code(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    login_as("editor")
    db.add(
        AppSetting(
            key="import_folder_errors",
            value={
                "import/editor": "folder cannot be read",
                "import/other": "folder is not writable",
            },
        )
    )
    db.commit()
    assert client.get("/api/v1/import/status").json()["folder_error_codes"] == {
        "import/editor": "not_readable",
        "import/other": "not_writable",
    }
    session = client.post("/api/v1/sessions", json=START).json()
    assert session["folder_error_code"] == "not_readable"


def ai_job_types(db: Session) -> list[str]:
    db.expire_all()
    return sorted(db.scalars(select(Job.type).where(Job.type.like("ai.%"))))


def test_closing_a_session_queues_the_readings(scene: Scene, editor: User) -> None:
    add_reader(scene.db)
    session = scene.session(editor, "scan_order", envelope=True, state="stopping")
    scene.file(session, scene.photos["back"][2], "a-envelope.jpg", T0, user=editor)
    scene.file(session, scene.photos["front"][0], "b1.jpg", SOON, user=editor)
    scene.file(session, scene.photos["back"][0], "b2.jpg", T0 + timedelta(seconds=2), user=editor)
    scene.update(session, LATER)
    assert session.state == "closed"
    assert ai_job_types(scene.db) == ["ai.read_back", "ai.read_envelope", "ai.read_front"]


def test_closing_a_fronts_only_session_queues_its_fronts(scene: Scene, editor: User) -> None:
    add_reader(scene.db)
    session = scene.session(editor, "fronts_only", state="stopping")
    scene.file(session, scene.photos["front"][0], "a.jpg", T0, user=editor)
    scene.db.commit()
    scene.update(session, LATER)
    assert session.state == "closed"
    assert ai_job_types(scene.db) == ["ai.read_front"]


def test_a_file_without_session_is_read(scene: Scene) -> None:
    add_reader(scene.db)
    pages = scene.file(None, scene.photos["front"][0], "single.jpg", T0)
    update_unsessioned(scene.db, pages.id, LATER)
    scene.db.commit()
    assert ai_job_types(scene.db) == ["ai.read_front"]
