import asyncio
import errno
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from tests.photos.generate import generate_files
from umseitig.config import Settings
from umseitig.imports import importer, sessions, upload_routes
from umseitig.imports.sessions import fail_abandoned_uploads
from umseitig.jobs import worker
from umseitig.jobs.worker import run_worker
from umseitig.models import Album, ImportLoad, ImportSession, Photo, PhotoSide, SourceFile, User
from umseitig.storage import originals
from umseitig.storage.previews import preview_relpaths, render_previews

HEADERS = {"X-Umseitig": "1"}
Upload = list[tuple[str, bytes]]


@pytest.fixture
def editor_client(login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


@pytest.fixture(scope="session")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return generate_files(tmp_path_factory.mktemp("files"))


def upload(client: TestClient, items: Upload, **data: str) -> Any:
    return client.post(
        "/api/v1/uploads",
        files=[("files[]", (name, content, "application/octet-stream")) for name, content in items],
        data={"pairing_mode": "scan_order"} | data,
    )


def uploaded_photo(
    client: TestClient, photos: dict[str, list[Path]]
) -> tuple[UUID, dict[str, Any]]:
    response = upload(
        client,
        [("front.jpg", photos["front"][0].read_bytes())],
        pairing_mode="fronts_only",
    )
    assert response.status_code == 201
    (pair,) = response.json()["loads"][0]["pairs"]
    return UUID(pair["photo_id"]), pair


def add_back(client: TestClient, photo_id: UUID, content: bytes, **data: str) -> Any:
    return client.post(
        f"/api/v1/photos/{photo_id}/back", files={"file": ("back.jpg", content)}, data=data
    )


def test_upload_four_images_closes_session(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    sources = [
        test_photos["front"][0],
        test_photos["back"][0],
        test_photos["front"][1],
        test_photos["back"][1],
    ]
    response = upload(
        editor_client,
        [(f"s{n}.jpg", path.read_bytes()) for n, path in enumerate(sources)],
        album_name="Holiday",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "upload" and body["state"] == "closed"
    assert body["album"]["name"] == "Holiday" and body["pending_files"] == 0
    (load,) = body["loads"]
    assert load["closed"] and len(load["pairs"]) == 2 and load["warnings"] == []
    assert all(pair["back"] is not None for pair in load["pairs"])
    photos = db.scalars(select(Photo)).all()
    assert len(photos) == 2 and all(p.visible for p in photos)
    rows = db.scalars(select(SourceFile)).all()
    assert {(r.channel, r.state, r.imported_by) for r in rows} == {
        ("upload", "imported", db.scalars(select(ImportSession.user_id)).one())
    }
    assert db.scalars(select(Album.name)).all() == ["Holiday"]


def test_upload_writes_nothing_while_it_streams_the_files(
    editor_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    # an open write transaction would hold the SQLite write lock for the whole copy
    steps: list[str] = []
    real_stream = upload_routes._stream

    def stream(*args: Any, **kwargs: Any) -> Path:
        steps.append("stream")
        return real_stream(*args, **kwargs)

    def record(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("INSERT"):
            steps.append("insert")

    monkeypatch.setattr(upload_routes, "_stream", stream)
    engine = editor_client.app.state.engine  # type: ignore[attr-defined]
    event.listen(engine, "before_cursor_execute", record)
    try:
        sources = [test_photos["front"][0], test_photos["back"][0]]
        response = upload(
            editor_client,
            [(f"s{n}.jpg", p.read_bytes()) for n, p in enumerate(sources)],
            album_name="Holiday",
        )
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert response.status_code == 201
    assert steps.count("stream") == 2
    assert steps.index("insert") > max(i for i, step in enumerate(steps) if step == "stream")


class Killed(Exception):  # stands in for the server dying inside the request
    pass


def die_on_import(monkeypatch: pytest.MonkeyPatch, which: int) -> list[UUID]:
    """Lets the import of the `which`-th file of a request raise; returns the imported row ids."""
    real_import = upload_routes._import
    calls: list[UUID] = []

    def import_then_die(request: Any, row_id: UUID, path: Path) -> None:
        calls.append(row_id)
        if len(calls) == which:
            raise Killed
        real_import(request, row_id, path)

    monkeypatch.setattr(upload_routes, "_import", import_then_die)
    return calls


def cut_off_upload(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, photos: dict[str, list[Path]]
) -> tuple[ImportSession, SourceFile]:
    """A two-file upload whose second file is never imported; the row is old enough to be swept."""
    with monkeypatch.context() as patch:
        calls = die_on_import(patch, 2)
        items = [(f"s{n}.jpg", photos["front"][n].read_bytes()) for n in range(2)]
        with pytest.raises(Killed):
            upload(client, items, pairing_mode="fronts_only")
    session = db.scalars(select(ImportSession)).one()
    assert session.state == "stopping"
    row = db.get_one(SourceFile, calls[1])
    assert row.state == "ready"
    row.last_change_at -= timedelta(hours=2)
    db.commit()
    return session, row


def wait_until_settled(db: Session, session: ImportSession) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        db.expire_all()
        if db.get_one(ImportSession, session.id).state != "stopping":
            break
        time.sleep(0.05)


@contextmanager
def worker_running(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(sessions, "get_settings", lambda: settings)  # the pairing job reads it
    stop = threading.Event()
    thread = threading.Thread(
        target=run_worker, args=(settings,), kwargs={"stop": stop, "idle_sleep": 0.05}
    )
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(10)


def test_worker_start_settles_an_upload_cut_off_by_a_restart(
    editor_client: TestClient,
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    session, row = cut_off_upload(editor_client, db, monkeypatch, test_photos)
    with worker_running(settings, monkeypatch):
        wait_until_settled(db, session)
    db.expire_all()
    # like any failed file, it sends the session to the check, where a person can finish it
    assert db.get_one(ImportSession, session.id).state == "checking"
    assert (row.state, row.error_code) == ("failed", "internal_error")


def test_a_running_worker_settles_an_upload_cut_off_by_a_server_restart(
    editor_client: TestClient,
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    # the server dies, the worker keeps running: the sweep is part of its throttled housekeeping
    monkeypatch.setattr(worker, "PURGE_EVERY", timedelta(seconds=0.1))
    with worker_running(settings, monkeypatch):
        time.sleep(0.5)  # the sweep at its start found nothing
        session, row = cut_off_upload(editor_client, db, monkeypatch, test_photos)
        wait_until_settled(db, session)
    db.expire_all()
    assert db.get_one(ImportSession, session.id).state == "checking"
    assert (row.state, row.error_code) == ("failed", "internal_error")


def test_a_swept_upload_is_not_imported_late(
    editor_client: TestClient,
    db: Session,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    _, row = cut_off_upload(editor_client, db, monkeypatch, test_photos)
    fail_abandoned_uploads(db, datetime.now(UTC))
    db.commit()
    importer.import_path(
        engine,
        settings,
        row.id,
        test_photos["front"][1],
        delete_source=False,
        enqueue_pairing=False,
    )
    db.expire_all()
    assert (row.state, row.error_code) == ("failed", "internal_error")
    assert db.scalars(select(PhotoSide).where(PhotoSide.source_file_id == row.id)).all() == []


def test_an_add_back_cut_off_in_a_closed_session_is_swept(
    editor_client: TestClient,
    db: Session,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    photo_id, _ = uploaded_photo(editor_client, test_photos)
    session = db.scalars(select(ImportSession)).one()
    assert session.state == "closed"
    with monkeypatch.context() as patch:
        calls = die_on_import(patch, 1)
        with pytest.raises(Killed):
            add_back(editor_client, photo_id, test_photos["back"][0].read_bytes())
    row = db.get_one(SourceFile, calls[0])
    assert (row.state, row.added_back, row.session_id) == ("ready", True, session.id)
    fail_abandoned_uploads(db, row.last_change_at + sessions.ABANDONED_AFTER + timedelta(seconds=1))
    db.commit()
    db.expire_all()
    assert (row.state, row.error_code) == ("failed", "internal_error")
    sessions.run_pairing_job(engine, settings, {"session_id": str(session.id)})
    db.expire_all()
    assert db.get_one(ImportSession, session.id).state == "closed"


def test_a_recent_unfinished_upload_is_left_alone(editor_client: TestClient, db: Session) -> None:
    now = datetime.now(UTC)
    user = db.scalars(select(User)).first()
    assert user is not None
    row = SourceFile(
        channel="upload",
        original_name="x.jpg",
        state="ready",
        imported_by=user.id,
        last_change_at=now - timedelta(minutes=5),
    )
    db.add(row)
    db.commit()
    fail_abandoned_uploads(db, now)
    db.commit()
    assert row.state == "ready"


def test_upload_three_images_needs_checking(
    editor_client: TestClient, test_photos: dict[str, list[Path]]
) -> None:
    sources = [test_photos["front"][0], test_photos["back"][0], test_photos["front"][1]]
    response = upload(editor_client, [(f"s{n}.jpg", p.read_bytes()) for n, p in enumerate(sources)])
    body = response.json()
    assert body["state"] == "checking" and body["album"] is None
    (load,) = body["loads"]
    assert len(load["pairs"]) == 1 and len(load["waiting_backs"]) == 1


def test_upload_into_existing_album(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    album = Album(name="Old")
    db.add(album)
    db.commit()
    content = test_photos["front"][0].read_bytes()
    body = upload(
        editor_client, [("a.jpg", content)], pairing_mode="fronts_only", album_id=str(album.id)
    ).json()
    assert body["album"] == {"id": str(album.id), "name": "Old"}
    missing = upload(
        editor_client,
        [("a.jpg", content)],
        pairing_mode="fronts_only",
        album_id="018f0000-0000-7000-8000-000000000000",
    )
    assert (missing.status_code, missing.json()) == (404, {"detail": "album_not_found"})
    both = upload(editor_client, [("a.jpg", content)], album_id=str(album.id), album_name="X")
    assert both.status_code == 422


def test_upload_heic_fails_that_file(
    editor_client: TestClient, files: dict[str, Path], test_photos: dict[str, list[Path]]
) -> None:
    response = upload(
        editor_client,
        [
            ("a.jpg", test_photos["front"][0].read_bytes()),
            ("b.heic", files["heic_header"].read_bytes()),
        ],
        pairing_mode="fronts_only",
    )
    body = response.json()
    assert [(f["name"], f["error"], f["code"]) for f in body["failed_files"]] == [
        ("b.heic", "HEIC is not supported yet", "heic_unsupported")
    ]
    assert body["state"] == "checking" and len(body["loads"][0]["pairs"]) == 1


def test_upload_size_limit(
    editor_client: TestClient,
    settings: Settings,
    test_photos: dict[str, list[Path]],
) -> None:
    settings.max_file_mb = 1
    big = test_photos["front"][0].read_bytes().ljust(1024 * 1024 + 5, b"\0")
    response = upload(
        editor_client,
        [("big.jpg", big), ("small.jpg", test_photos["front"][0].read_bytes())],
        pairing_mode="fronts_only",
    )
    body = response.json()
    assert [(f["name"], f["error"], f["code"]) for f in body["failed_files"]] == [
        ("big.jpg", "file is larger than the size limit", "too_large")
    ]
    assert not list((settings.data_dir / "tmp").iterdir())


def test_upload_name_is_not_a_path(
    editor_client: TestClient,
    db: Session,
    settings: Settings,
    test_photos: dict[str, list[Path]],
) -> None:
    name = "../../evil/" + "x" * 300 + ".jpg"
    response = upload(
        editor_client,
        [(name, test_photos["front"][0].read_bytes())],
        pairing_mode="fronts_only",
    )
    assert response.status_code == 201
    (row,) = db.scalars(select(SourceFile)).all()
    assert row.original_name == name[:255]
    assert row.stored_relpath is not None and row.stored_relpath.startswith("originals/")
    assert not (settings.data_dir.parent / "evil").exists()
    assert not (settings.data_dir / "evil").exists()
    assert not list((settings.data_dir / "tmp").iterdir())


def test_add_back_replaces_and_frees_old_back(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    photo_id, pair = uploaded_photo(editor_client, test_photos)
    first = add_back(editor_client, photo_id, test_photos["back"][0].read_bytes())
    assert first.status_code == 200
    one = first.json()
    assert one["photo_id"] == str(photo_id) and one["version"] == 2
    assert one["back"]["file_name"] == "back.jpg" and one["back"]["preview_400"] is None

    second = add_back(
        editor_client, photo_id, test_photos["back"][1].read_bytes(), version=str(one["version"])
    )
    two = second.json()
    assert second.status_code == 200 and two["version"] == 3

    sides = {s.id: s for s in db.scalars(select(PhotoSide))}
    assert sides[UUID(pair["front"]["id"])].kind == "front"
    new = sides[UUID(two["back"]["id"])]
    assert (new.kind, new.photo_id) == ("back", photo_id)
    old = sides[UUID(one["back"]["id"])]
    assert (old.kind, old.photo_id) == ("back", None)
    backs = [s for s in sides.values() if s.photo_id == photo_id and s.kind == "back"]
    assert backs == [new]
    assert db.get_one(Photo, photo_id).version == 3
    channels = {r.channel: r.session_id for r in db.scalars(select(SourceFile))}
    assert set(channels) == {"upload"}


def test_add_back_conflicts_and_bad_input(
    editor_client: TestClient,
    db: Session,
    files: dict[str, Path],
    test_photos: dict[str, list[Path]],
) -> None:
    photo_id, _ = uploaded_photo(editor_client, test_photos)
    back = test_photos["back"][0].read_bytes()
    stale = add_back(editor_client, photo_id, back, version="7")
    assert (stale.status_code, stale.json()) == (409, {"detail": "version_conflict"})

    two_pages = add_back(editor_client, photo_id, files["tiff_2page"].read_bytes())
    assert two_pages.status_code == 422
    broken = add_back(editor_client, photo_id, files["heic_header"].read_bytes())
    assert (broken.status_code, broken.json()) == (422, {"detail": "heic_unsupported"})
    missing = add_back(editor_client, UUID(int=1), back)
    assert (missing.status_code, missing.json()) == (404, {"detail": "not_found"})

    db.expire_all()
    assert db.get_one(Photo, photo_id).version == 1
    attached = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo_id)).all()
    assert [s.kind for s in attached] == ["front"]
    # nothing rejected is left behind as a waiting back
    loose = db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id.is_(None), PhotoSide.discarded_at.is_(None))
    ).all()
    assert loose == []


def test_preview_pending_then_served(
    editor_client: TestClient,
    db: Session,
    settings: Settings,
    test_photos: dict[str, list[Path]],
) -> None:
    _, pair = uploaded_photo(editor_client, test_photos)
    side_id = UUID(pair["front"]["id"])
    url = f"/api/v1/sides/{side_id}/preview/400"
    pending = editor_client.get(url)
    assert (pending.status_code, pending.json()) == (404, {"detail": "preview_pending"})

    side = db.get_one(PhotoSide, side_id)
    row = db.get_one(SourceFile, side.source_file_id)
    assert row.stored_relpath is not None and row.media_type is not None
    render_previews(
        settings.data_dir,
        row.stored_relpath,
        side_id,
        0,
        max_pixels=settings.max_megapixels * 1_000_000,
        media_type=row.media_type,
    )
    served = editor_client.get(url)
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/webp"
    assert served.headers["cache-control"] == "private, no-cache"
    named = editor_client.get(f"{url}?v=0")
    assert named.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert served.content == (settings.data_dir / preview_relpaths(side_id, 0)["400"]).read_bytes()
    assert editor_client.get(f"/api/v1/sides/{side_id}/preview/2048").status_code == 200
    assert editor_client.get(f"/api/v1/sides/{side_id}/preview/800").status_code == 422

    side.discarded_at = side.created_at
    db.commit()
    # editors still see discarded images (the trash page shows them)
    assert editor_client.get(url).status_code == 200


def make_side(db: Session, user_id: UUID) -> tuple[PhotoSide, Photo]:
    photo = Photo()
    db.add(photo)
    db.flush()
    file = SourceFile(
        channel="upload", original_name="x.jpg", state="imported", imported_by=user_id
    )
    db.add(file)
    db.flush()
    side = PhotoSide(
        source_file_id=file.id, page_index=0, photo_id=photo.id, kind="front", width=1, height=1
    )
    db.add(side)
    db.commit()
    return side, photo


@pytest.mark.parametrize(
    ("actor", "status"),
    [("anonymous", 401), ("viewer", 404), ("editor", 404), ("admin", 404)],
)
def test_preview_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    make_user: Callable[..., Any],
    actor: str,
    status: int,
) -> None:
    side, _ = make_side(db, make_user("editor", username="owner").id)
    if actor != "anonymous":
        login_as(actor)
    response = client.get(f"/api/v1/sides/{side.id}/preview/400")
    assert response.status_code == status
    if status == 404:
        # the photo is still in the import check: viewers may not see it at all
        assert response.json() == {
            "detail": "not_found" if actor == "viewer" else "preview_pending"
        }


@pytest.mark.parametrize(
    ("actor", "status"),
    [("anonymous", 401), ("viewer", 403), ("editor", 201), ("admin", 201)],
)
def test_upload_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    test_photos: dict[str, list[Path]],
    actor: str,
    status: int,
) -> None:
    if actor != "anonymous":
        login_as(actor)
    response = client.post(
        "/api/v1/uploads",
        files=[("files[]", ("a.jpg", test_photos["front"][0].read_bytes()))],
        data={"pairing_mode": "fronts_only"},
        headers=HEADERS,
    )
    assert response.status_code == status


@pytest.mark.parametrize(
    ("actor", "status"),
    [("anonymous", 401), ("viewer", 403), ("editor", 200), ("admin", 200)],
)
def test_add_back_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    make_user: Callable[..., Any],
    test_photos: dict[str, list[Path]],
    actor: str,
    status: int,
) -> None:
    _, photo = make_side(db, make_user("editor", username="owner").id)
    if actor != "anonymous":
        login_as(actor)
    response = client.post(
        f"/api/v1/photos/{photo.id}/back",
        files={"file": ("b.jpg", test_photos["back"][0].read_bytes())},
        headers=HEADERS,
    )
    assert response.status_code == status


def session_of(client: TestClient, body: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = client.get(f"/api/v1/sessions/{body['id']}").json()
    return result


def test_added_back_shows_in_closed_session(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    opened = upload(
        editor_client,
        [
            ("s0.jpg", test_photos["front"][0].read_bytes()),
            ("s1.jpg", test_photos["back"][0].read_bytes()),
        ],
    ).json()
    assert opened["state"] == "closed"
    (pair,) = opened["loads"][0]["pairs"]
    added = add_back(
        editor_client, UUID(pair["photo_id"]), test_photos["back"][1].read_bytes()
    ).json()

    body = session_of(editor_client, opened)
    (load,) = body["loads"]
    assert body["state"] == "closed"
    assert load["pairs"][0]["back"]["id"] == added["back"]["id"]
    # the freed old back is listed, but a closed session has nothing left to check
    assert [s["id"] for s in load["waiting_backs"]] == [pair["back"]["id"]]
    assert load["warnings"] == []
    new = db.get_one(SourceFile, db.get_one(PhotoSide, UUID(added["back"]["id"])).source_file_id)
    assert (new.session_id, new.load_number) == (UUID(opened["id"]), 1)
    summary = editor_client.get("/api/v1/sessions").json()
    assert [s["warning_count"] for s in summary] == [0]


def test_add_back_to_open_load_is_refused(
    editor_client: TestClient,
    db: Session,
    settings: Settings,
    test_photos: dict[str, list[Path]],
) -> None:
    opened = upload(
        editor_client,
        [
            ("s0.jpg", test_photos["front"][0].read_bytes()),
            ("s1.jpg", test_photos["back"][0].read_bytes()),
        ],
    ).json()
    (pair,) = opened["loads"][0]["pairs"]
    load = db.get_one(ImportLoad, (UUID(opened["id"]), 1))
    load.closed_at = None
    db.commit()
    before = db.scalars(select(SourceFile.id)).all()
    response = add_back(editor_client, UUID(pair["photo_id"]), test_photos["back"][1].read_bytes())
    assert (response.status_code, response.json()) == (409, {"detail": "load_open"})
    db.expire_all()
    assert db.scalars(select(SourceFile.id)).all() == before
    assert db.get_one(Photo, UUID(pair["photo_id"])).version == 1
    assert not list((settings.data_dir / "tmp").iterdir())


def call_asgi(client: TestClient, path: str, headers: dict[str, str]) -> tuple[int, bytes]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("the body was read")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "scheme": "https",
        "http_version": "1.1",
        "server": ("testserver", 443),
        "client": ("203.0.113.1", 1),
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    asyncio.run(client.app(scope, receive, send))  # type: ignore[arg-type]
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


@pytest.mark.parametrize("path", ["/api/v1/uploads", f"/api/v1/photos/{UUID(int=1)}/back"])
def test_multipart_without_session_is_refused_unread(client: TestClient, path: str) -> None:
    headers = {"X-Umseitig": "1", "Content-Length": "10", "Content-Type": "multipart/form-data"}
    status, body = call_asgi(client, path, headers)
    assert (status, json.loads(body)) == (401, {"detail": "not_authenticated"})


@pytest.mark.parametrize("path", ["/api/v1/uploads", f"/api/v1/photos/{UUID(int=1)}/back"])
def test_multipart_with_a_made_up_session_is_refused_unread(client: TestClient, path: str) -> None:
    headers = {
        "X-Umseitig": "1",
        "Content-Length": "10",
        "Content-Type": "multipart/form-data",
        "Cookie": "umseitig_session=x",
    }
    status, body = call_asgi(client, path, headers)
    assert (status, json.loads(body)) == (401, {"detail": "not_authenticated"})


@pytest.mark.parametrize("path", ["/api/v1/uploads", f"/api/v1/photos/{UUID(int=1)}/back"])
def test_multipart_from_a_viewer_is_refused_unread(
    login_as: Callable[[str], TestClient], path: str
) -> None:
    viewer = login_as("viewer")
    headers = {
        "X-Umseitig": "1",
        "Content-Length": "10",
        "Content-Type": "multipart/form-data",
        "Cookie": f"umseitig_session={viewer.cookies['umseitig_session']}",
    }
    status, body = call_asgi(viewer, path, headers)
    assert (status, json.loads(body)) == (403, {"detail": "forbidden"})


@pytest.mark.parametrize("path", ["/api/v1/uploads", f"/api/v1/photos/{UUID(int=1)}/back"])
@pytest.mark.parametrize("length", [None, str(1024 * 1024 * 50 + 1)])
def test_multipart_size_is_capped_unread(
    editor_client: TestClient, settings: Settings, path: str, length: str | None
) -> None:
    settings.max_file_mb = 1
    token = editor_client.cookies["umseitig_session"]
    headers = {"X-Umseitig": "1", "Cookie": f"umseitig_session={token}"}
    if length is not None:
        headers["Content-Length"] = length
    status, body = call_asgi(editor_client, path, headers)
    assert (status, json.loads(body)) == (413, {"detail": "too_large"})


def test_add_back_to_loose_photo_stays_sessionless(
    editor_client: TestClient,
    db: Session,
    make_user: Callable[..., Any],
    test_photos: dict[str, list[Path]],
) -> None:
    _, photo = make_side(db, make_user("editor", username="owner").id)
    added = add_back(editor_client, photo.id, test_photos["back"][0].read_bytes()).json()
    new = db.get_one(SourceFile, db.get_one(PhotoSide, UUID(added["back"]["id"])).source_file_id)
    assert (new.session_id, new.load_number) == (None, None)


def three_scans(client: TestClient, photos: dict[str, list[Path]]) -> dict[str, Any]:
    """Scan order F1 B1 F2: one pair, and F2 waits as a back, so the session is in the check."""
    sources = [photos["front"][0], photos["back"][0], photos["front"][1]]
    body: dict[str, Any] = upload(
        client, [(f"s{n}.jpg", p.read_bytes()) for n, p in enumerate(sources)]
    ).json()
    assert body["state"] == "checking"
    return body


def shift_body(pair: dict[str, Any], version: int) -> dict[str, Any]:
    return {"side_id": pair["front"]["id"], "photo_id": pair["photo_id"], "version": version}


def no_dangling_sides(db: Session) -> list[PhotoSide]:
    db.expire_all()
    return list(
        db.scalars(
            select(PhotoSide).where(PhotoSide.kind == "pending", PhotoSide.discarded_at.is_(None))
        )
    )


def test_shift_after_adding_a_back_to_a_photo_without_one(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    (pair,) = three_scans(editor_client, test_photos)["loads"][0]["pairs"]
    request = {"photo_id": pair["photo_id"], "version": pair["version"]}
    assert editor_client.post("/api/v1/pairs/no-back", json=request).status_code == 200
    added = add_back(editor_client, UUID(pair["photo_id"]), test_photos["back"][1].read_bytes())
    assert added.status_code == 200
    response = editor_client.post(
        "/api/v1/pairs/shift", json=shift_body(pair, added.json()["version"])
    )
    assert response.status_code == 200
    assert no_dangling_sides(db) == []
    new = db.get_one(PhotoSide, UUID(added.json()["back"]["id"]))
    assert (new.kind, new.photo_id, new.discarded_at) == ("back", None, None)


def test_shift_after_replacing_a_back_keeps_every_scan_in_view(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    (pair,) = three_scans(editor_client, test_photos)["loads"][0]["pairs"]
    added = add_back(editor_client, UUID(pair["photo_id"]), test_photos["back"][1].read_bytes())
    assert added.status_code == 200
    new = db.get_one(PhotoSide, UUID(added.json()["back"]["id"]))
    assert new.position is None  # an added back is no part of the scan order
    response = editor_client.post(
        "/api/v1/pairs/shift", json=shift_body(pair, added.json()["version"])
    )
    assert response.status_code == 200
    assert no_dangling_sides(db) == []


def full_disk_on_call(monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    real = originals.store_original
    calls = 0

    def store(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == number:
            raise OSError(errno.ENOSPC, "No space left on device", "/secret/path")
        return real(*args, **kwargs)

    monkeypatch.setattr(importer, "store_original", store)


def test_error_while_importing_fails_that_upload_only(
    editor_client: TestClient,
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    full_disk_on_call(monkeypatch, 2)
    names = ("a.jpg", "b.jpg", "c.jpg")
    response = upload(
        editor_client,
        [(n, test_photos["front"][i].read_bytes()) for i, n in enumerate(names)],
        pairing_mode="fronts_only",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "checking" and body["pending_files"] == 0
    assert [(f["name"], f["error"], f["code"]) for f in body["failed_files"]] == [
        ("b.jpg", "the server could not store the file", "internal_error")
    ]
    assert "/secret/path" not in response.text
    assert len(body["loads"][0]["pairs"]) == 2
    assert {r.state for r in db.scalars(select(SourceFile))} == {"imported", "failed"}
    assert not list((settings.data_dir / "tmp").iterdir())


def test_error_while_importing_a_back_fails_that_back(
    editor_client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    photo_id, _ = uploaded_photo(editor_client, test_photos)
    full_disk_on_call(monkeypatch, 1)
    response = add_back(editor_client, photo_id, test_photos["back"][0].read_bytes())
    assert (response.status_code, response.json()) == (
        500,
        {"detail": "internal_error"},
    )
    db.expire_all()
    assert {r.state for r in db.scalars(select(SourceFile))} == {"imported", "failed"}
    assert db.get_one(Photo, photo_id).version == 1


def test_uploads_are_not_hashed_again_for_a_delete_that_the_route_does(
    editor_client: TestClient, monkeypatch: pytest.MonkeyPatch, test_photos: dict[str, list[Path]]
) -> None:
    hashed: list[Path] = []
    real = originals.sha256_file

    def counting(path: Path) -> str:
        hashed.append(path)
        return real(path)

    monkeypatch.setattr(importer, "sha256_file", counting)
    photo_id, _ = uploaded_photo(editor_client, test_photos)
    assert add_back(editor_client, photo_id, test_photos["back"][0].read_bytes()).status_code == 200
    assert hashed == []


def test_add_back_that_fixes_the_load_settles_the_session(
    editor_client: TestClient, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    opened = upload(
        editor_client, [("s0.jpg", test_photos["front"][0].read_bytes())], pairing_mode="two_page"
    ).json()
    assert opened["state"] == "checking"
    assert [w["code"] for w in opened["loads"][0]["warnings"]] == ["odd_pages"]
    (pair,) = opened["loads"][0]["pairs"]
    added = add_back(editor_client, UUID(pair["photo_id"]), test_photos["back"][0].read_bytes())
    assert added.status_code == 200
    body = session_of(editor_client, opened)
    assert (body["state"], body["loads"][0]["warnings"]) == ("closed", [])
    assert all(p.visible for p in db.scalars(select(Photo)))


def test_refused_back_leaves_no_warning_on_the_load(
    editor_client: TestClient, files: dict[str, Path], test_photos: dict[str, list[Path]]
) -> None:
    opened = three_scans(editor_client, test_photos)
    (pair,) = opened["loads"][0]["pairs"]
    before = [w["code"] for w in opened["loads"][0]["warnings"]]
    refused = add_back(editor_client, UUID(pair["photo_id"]), files["heic_header"].read_bytes())
    assert refused.status_code == 422
    body = session_of(editor_client, opened)
    assert [w["code"] for w in body["loads"][0]["warnings"]] == before
    assert "failed_file" not in before
    assert len(body["failed_files"]) == 1  # the refusal is still listed


def test_back_added_to_a_loose_photo_can_be_attached_again(
    editor_client: TestClient,
    db: Session,
    make_user: Callable[..., Any],
    test_photos: dict[str, list[Path]],
) -> None:
    _, photo = make_side(db, make_user("editor", username="owner").id)
    added = add_back(editor_client, photo.id, test_photos["back"][0].read_bytes()).json()
    request = {"photo_id": str(photo.id), "version": added["version"]}
    assert editor_client.post("/api/v1/pairs/no-back", json=request).status_code == 200
    attach = {**request, "version": added["version"] + 1, "side_id": added["back"]["id"]}
    response = editor_client.post("/api/v1/pairs/attach", json=attach)
    assert response.status_code == 200
    db.expire_all()
    assert db.get_one(PhotoSide, UUID(added["back"]["id"])).photo_id == photo.id
