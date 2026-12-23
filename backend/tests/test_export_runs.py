import datetime as dt
import errno
import hashlib
import threading
import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, event, func, select, update
from sqlalchemy.orm import Session

from tests.exporthelpers import make_image, read_tags, seed_photo
from umseitig.config import Settings
from umseitig.export import job
from umseitig.export.build import build_export_file
from umseitig.export.errors import ExportError
from umseitig.export.metadata import ExifTool
from umseitig.export.secrets import SecretUnreadable
from umseitig.export.targets import REGISTRY
from umseitig.export.targets.base import TargetError, TargetUnreachable
from umseitig.export.targets.folder import FolderTarget
from umseitig.jobs import queue
from umseitig.jobs.queue import Priority, RetryLater
from umseitig.jobs.worker import _run
from umseitig.library import trash
from umseitig.models import (
    Album,
    AlbumPhoto,
    ExportItem,
    ExportRun,
    ExportTarget,
    Job,
    Photo,
    PhotoSide,
    User,
    now,
)

DAY = dt.datetime(1974, 6, 14, 12)


@pytest.fixture
def settings(settings: Settings, tmp_path: Path) -> Settings:
    export = tmp_path / "export"
    export.mkdir()
    return settings.model_copy(update={"export_dir": export})


@pytest.fixture
def editor(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


@pytest.fixture
def admin_client(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("admin")


@pytest.fixture
def target(db: Session) -> ExportTarget:
    row = ExportTarget(name="Disk", type="folder", settings={"subfolder": "kids"})
    db.add(row)
    db.commit()
    return row


class Maker:
    def __init__(self, db: Session, settings: Settings, tmp_path: Path) -> None:
        self.db, self.settings, self.tmp_path, self.count = db, settings, tmp_path, 0

    def photo(self, *, album: Album | None = None, **fields: Any) -> Photo:
        self.count += 1
        image = make_image(self.tmp_path / f"p{self.count}.jpg", (40 + self.count, 30))
        fields.setdefault("date_value", DAY + timedelta(days=self.count))
        fields.setdefault("date_precision", "day" if fields["date_value"] else None)
        photo = seed_photo(self.db, self.settings, image, **fields)
        if album is not None:
            self.db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=self.count))
            self.db.commit()
        return photo

    def album(self, name: str) -> Album:
        album = Album(name=name)
        self.db.add(album)
        self.db.commit()
        return album


@pytest.fixture
def make(db: Session, settings: Settings, tmp_path: Path) -> Maker:
    return Maker(db, settings, tmp_path)


def start(
    client: TestClient, target: ExportTarget, ids: list[Any] | None = None, **body: Any
) -> Any:
    payload = {"target_id": str(target.id), **body}
    if ids is not None:
        payload["photo_ids"] = [str(i) for i in ids]
    return client.post("/api/v1/exports", json=payload)


def run_all(engine: Engine, settings: Settings, run_id: Any) -> int:
    batches = 1
    while job.run_batch(engine, settings, uuid.UUID(str(run_id))):
        batches += 1
    return batches


def items(db: Session, run_id: Any) -> list[ExportItem]:
    db.expire_all()
    return list(
        db.scalars(
            select(ExportItem)
            .where(ExportItem.run_id == uuid.UUID(str(run_id)))
            .order_by(ExportItem.album_name, ExportItem.file_name)
        )
    )


def exported(settings: Settings) -> list[str]:
    root = settings.export_dir
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


# --- starting a run --------------------------------------------------------------------------


def test_run_is_saved_with_planned_names_and_queued(
    editor: TestClient, db: Session, target: ExportTarget, make: Maker
) -> None:
    trip = make.album("Urlaub")
    a = make.photo(album=trip)
    b = make.photo(album=trip)
    c = make.photo(album=trip, date_value=None, date_precision=None)
    response = start(editor, target, [c.id, b.id, a.id])
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["state"], body["target_name"]) == ("waiting", "Disk")
    assert body["counts"]["waiting"] == 3
    rows = items(db, body["id"])
    assert [(i.album_name, i.file_name, i.state) for i in rows] == [
        ("Urlaub", "1974-06-15_001.jpg", "waiting"),
        ("Urlaub", "1974-06-16_002.jpg", "waiting"),
        ("Urlaub", "undated_003.jpg", "waiting"),
    ]
    run = db.get(ExportRun, uuid.UUID(body["id"]))
    assert run is not None
    assert (run.content_language, run.template) == (
        "de",
        "{own_description}\n{back_text}\n{names}\n{caption}\n{date_note}",
    )
    queued = db.scalars(select(Job).where(Job.type == "export.run")).all()
    assert len(queued) == 1
    assert queued[0].payload == {"run_id": body["id"]}
    assert (queued[0].priority, queued[0].dedupe_key) == (Priority.EXPORT, f"export.run:{run.id}")


def test_albums_per_photo(
    editor: TestClient, db: Session, target: ExportTarget, make: Maker
) -> None:
    zoo, beach = make.album("Zoo"), make.album("beach")
    in_both = make.photo(album=zoo)
    db.add(AlbumPhoto(album_id=beach.id, photo_id=in_both.id, position=1))
    origin = make.photo(album=zoo, origin_album_id=beach.id)
    loose = make.photo()
    db.commit()
    ids = [in_both.id, origin.id, loose.id]
    default = start(editor, target, ids).json()
    names = {i.photo_id: i.album_name for i in items(db, default["id"])}
    assert names == {in_both.id: "beach", origin.id: "beach", loose.id: "Ohne Album"}
    chosen = start(editor, target, ids, album_id=str(zoo.id)).json()
    assert {i.album_name for i in items(db, chosen["id"])} == {"Zoo"}
    assert db.get(ExportRun, uuid.UUID(chosen["id"])).album_id == zoo.id  # type: ignore[union-attr]


def test_numbers_count_per_album_folder(
    editor: TestClient, db: Session, target: ExportTarget, make: Maker
) -> None:
    zoo, beach = make.album("Zoo"), make.album("Beach")
    photos = [make.photo(album=zoo), make.photo(album=beach), make.photo(album=zoo)]
    run = start(editor, target, [p.id for p in photos]).json()
    assert [(i.album_name, i.file_name) for i in items(db, run["id"])] == [
        ("Beach", "1974-06-16_001.jpg"),
        ("Zoo", "1974-06-15_001.jpg"),
        ("Zoo", "1974-06-17_002.jpg"),
    ]


def test_whole_album_without_ids(
    editor: TestClient, db: Session, target: ExportTarget, make: Maker
) -> None:
    trip = make.album("Urlaub")
    make.photo(album=trip)
    make.photo(album=trip)
    make.photo()
    run = editor.post(
        "/api/v1/exports", json={"target_id": str(target.id), "album_id": str(trip.id)}
    ).json()
    assert run["counts"]["waiting"] == 2


def test_bad_requests(editor: TestClient, db: Session, target: ExportTarget, make: Maker) -> None:
    photo = make.photo()
    trashed = make.photo(deleted_at=now())
    assert editor.post("/api/v1/exports", json={"target_id": str(target.id)}).status_code == 422
    empty = editor.post("/api/v1/exports", json={"target_id": str(target.id), "photo_ids": []})
    assert empty.status_code == 422
    too_many = start(editor, target, [uuid.uuid4() for _ in range(5001)])
    assert too_many.status_code == 422
    unknown = start(editor, target, [photo.id, trashed.id, uuid.uuid4()])
    assert (unknown.status_code, unknown.json()["detail"]) == (422, "photos_not_found")
    assert len(unknown.json()["photo_ids"]) == 2
    nobody = editor.post(
        "/api/v1/exports", json={"target_id": str(uuid.uuid4()), "photo_ids": [str(photo.id)]}
    )
    assert nobody.status_code == 404
    gone = start(editor, target, [photo.id], album_id=str(uuid.uuid4()))
    assert gone.json()["detail"] == "album_not_found"
    assert db.scalar(select(func.count()).select_from(ExportRun)) == 0
    target.enabled = False
    db.commit()
    off = start(editor, target, [photo.id])
    assert (off.status_code, off.json()["detail"]) == (409, "target_disabled")


def test_preflight(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    sent, fresh, undated = make.photo(), make.photo(), make.photo(date_value=None)
    first = start(editor, target, [sent.id]).json()
    run_all(engine, settings, first["id"])
    ids = [str(p.id) for p in (sent, fresh, undated)]
    counts = editor.post(
        "/api/v1/exports/preflight", json={"target_id": str(target.id), "photo_ids": ids}
    ).json()
    assert counts == {"photos": 3, "undated": 1, "unreviewed": 0, "already_exported": 1}
    no_target = editor.post("/api/v1/exports/preflight", json={"photo_ids": ids}).json()
    assert no_target["already_exported"] == 0
    assert editor.post("/api/v1/exports/preflight", json={}).status_code == 422


# --- running ---------------------------------------------------------------------------------


def test_run_writes_files_with_metadata(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    trip = make.album("Urlaub")
    a = make.photo(album=trip, own_description="Über den Wolken", tags=("Oma",))
    b = make.photo(album=trip, date_value=None)
    run = start(editor, target, [a.id, b.id]).json()
    assert run_all(engine, settings, run["id"]) == 1
    assert exported(settings) == [
        "kids/Urlaub/1974-06-15_001.jpg",
        "kids/Urlaub/undated_002.jpg",
    ]
    tags = read_tags(settings.export_dir / "kids/Urlaub/1974-06-15_001.jpg")
    assert tags["IFD0:ImageDescription"] == "Über den Wolken"
    assert tags["ExifIFD:DateTimeOriginal"].startswith("1974:06:15")
    undated = read_tags(settings.export_dir / "kids/Urlaub/undated_002.jpg")
    assert not [
        k
        for k in undated
        if "Date" in k and "FileModify" not in k and "FileAccess" not in k and "FileInode" not in k
    ]
    rows = items(db, run["id"])
    assert [(i.state, i.remote_id) for i in rows] == [
        ("done", "kids/Urlaub/1974-06-15_001.jpg"),
        ("done", "kids/Urlaub/undated_002.jpg"),
    ]
    assert all(i.file_sha256 and i.file_sha1 and i.attempts == 0 for i in rows)
    detail = editor.get(f"/api/v1/exports/{run['id']}").json()
    assert (detail["state"], detail["counts"]["done"], detail["failed"]) == ("done", 2, [])
    assert detail["finished_at"] is not None
    assert not list((settings.data_dir / "tmp").glob("export-*"))


def test_existing_file_gets_the_next_number(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photo = make.photo(album=make.album("Urlaub"))
    taken = settings.export_dir / "kids/Urlaub/1974-06-15_001.jpg"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"my own file")
    run = start(editor, target, [photo.id]).json()
    run_all(engine, settings, run["id"])
    assert taken.read_bytes() == b"my own file"
    assert exported(settings) == [
        "kids/Urlaub/1974-06-15_001.jpg",
        "kids/Urlaub/1974-06-15_002.jpg",
    ]
    [item] = items(db, run["id"])
    assert (item.state, item.file_name) == ("done", "1974-06-15_002.jpg")


def test_already_exported_is_skipped_unless_sent_anyway(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    a, b = make.photo(album=make.album("Urlaub")), make.photo()
    first = start(editor, target, [a.id]).json()
    run_all(engine, settings, first["id"])
    before = exported(settings)
    second = start(editor, target, [a.id, b.id]).json()
    assert second["counts"]["skipped"] == 1 and second["counts"]["waiting"] == 1
    run_all(engine, settings, second["id"])
    skipped = next(i for i in items(db, second["id"]) if i.photo_id == a.id)
    assert (skipped.state, skipped.file_name, skipped.remote_id) == ("skipped", None, None)
    assert exported(settings) == sorted([*before, "kids/Ohne Album/1974-06-16_001.jpg"])
    # all skipped: nothing to do, the run is done at once and no job is queued
    only = start(editor, target, [a.id]).json()
    assert only["state"] == "done" and only["finished_at"] is not None
    assert db.scalar(select(func.count()).select_from(Job)) == 3 - 1
    # sending anyway builds the same bytes: the folder already has them and keeps one copy
    again = start(editor, target, [a.id], send_anyway=True).json()
    run_all(engine, settings, again["id"])
    [item] = items(db, again["id"])
    assert (item.state, item.remote_id) == ("already_there", "kids/Urlaub/1974-06-15_001.jpg")
    assert exported(settings) == sorted([*before, "kids/Ohne Album/1974-06-16_001.jpg"])


def test_batches_continue_where_they_stopped(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job, "BATCH_ITEMS", 2)
    ids = [make.photo().id for _ in range(5)]
    run = start(editor, folder_target(db, "kids", 1), ids).json()
    rid = uuid.UUID(run["id"])
    assert job.run_batch(engine, settings, rid) is True
    db.expire_all()
    state = db.get(ExportRun, rid)
    assert state is not None and state.state == "running" and state.finished_at is None
    assert [i.state for i in items(db, rid)].count("done") == 2
    assert job.run_batch(engine, settings, rid) is True
    assert job.run_batch(engine, settings, rid) is False
    assert [i.state for i in items(db, rid)] == ["done"] * 5
    assert len(exported(settings)) == 5
    # nothing is left: another call changes nothing
    assert job.run_batch(engine, settings, rid) is False
    assert len(exported(settings)) == 5


def test_a_batch_ends_after_its_time(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job, "BATCH_SECONDS", 0)
    run = start(editor, target, [make.photo().id, make.photo().id]).json()
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is True
    assert [i.state for i in items(db, run["id"])] == ["waiting", "waiting"]


def test_the_job_requeues_itself_while_items_remain(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job, "BATCH_ITEMS", 2)
    monkeypatch.setattr(job, "get_settings", lambda: settings)
    run = start(editor, folder_target(db, "kids", 1), [make.photo().id for _ in range(3)]).json()
    for expected in ("queued", "done"):
        claimed = queue.claim(engine, "w", now())
        assert claimed is not None and claimed.type == "export.run"
        _run(engine, "w", claimed)
        db.expire_all()
        row = db.scalars(select(Job).where(Job.type == "export.run")).one()
        assert (row.state, row.attempts) == (expected, 0 if expected == "queued" else 1)
        # an ended run gives its key up, a continuing job keeps it
        assert row.dedupe_key == (f"export.run:{run['id']}" if expected == "queued" else None)
    assert len(exported(settings)) == 3
    assert queue.claim(engine, "w", now()) is None


def test_restart_does_not_duplicate_files(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    ids = [make.photo().id for _ in range(3)]
    run = start(editor, target, ids).json()
    run_all(engine, settings, run["id"])
    before = exported(settings)
    # the worker died after the file was linked but before the item was saved
    lost = items(db, run["id"])[1]
    lost.state, lost.remote_id, lost.file_name = "waiting", None, "1974-06-16_002.jpg"
    db.get(ExportRun, uuid.UUID(run["id"])).state = "running"  # type: ignore[union-attr]
    db.commit()
    assert run_all(engine, settings, run["id"]) == 1
    assert exported(settings) == before
    again = items(db, run["id"])[1]
    assert (again.state, again.remote_id) == ("already_there", "kids/Ohne Album/1974-06-16_002.jpg")
    db.expire_all()
    final = db.get(ExportRun, uuid.UUID(run["id"]))
    assert final is not None and final.state == "done"


def test_restart_after_the_photo_changed_does_not_duplicate_files(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    ids = [make.photo().id for _ in range(3)]
    run = start(editor, target, ids).json()
    run_all(engine, settings, run["id"])
    before = exported(settings)
    # the worker died after the file was linked but before the item was saved; then the photo
    # was cropped (as the crop backfill does), so the rebuild has other bytes
    lost = items(db, run["id"])[1]
    lost.state, lost.remote_id, lost.file_name = "waiting", None, "1974-06-16_002.jpg"
    db.get(ExportRun, uuid.UUID(run["id"])).state = "running"  # type: ignore[union-attr]
    side = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == lost.photo_id)).one()
    side.crop = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    db.commit()
    run_all(engine, settings, run["id"])
    assert exported(settings) == before
    again = items(db, run["id"])[1]
    assert (again.state, again.remote_id) == ("done", "kids/Ohne Album/1974-06-16_002.jpg")
    assert sha(settings.export_dir / (again.remote_id or "")) == again.file_sha256


def test_two_kills_in_a_row_do_not_duplicate_files(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = [make.photo().id for _ in range(3)]
    run = start(editor, target, ids).json()
    run_all(engine, settings, run["id"])
    before = exported(settings)
    # try 1 linked the file but died before the item was saved ...
    lost = items(db, run["id"])[1]
    lost.state, lost.remote_id, lost.file_name = "waiting", None, "1974-06-16_002.jpg"
    db.get(ExportRun, uuid.UUID(run["id"])).state = "running"  # type: ignore[union-attr]
    side = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == lost.photo_id)).one()
    side.crop = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    db.commit()

    def die(*_: Any) -> None:
        raise Crash

    # ... try 2 built the changed photo, saved its checksum, and died before linking it
    with monkeypatch.context() as patched:
        patched.setattr(FolderTarget, "_link", die)
        with pytest.raises(Crash):
            job.run_batch(engine, settings, uuid.UUID(run["id"]))
    run_all(engine, settings, run["id"])  # try 3 builds the same bytes as try 2
    # the killed try's hidden file stays until the next run after an hour removes it
    assert [f for f in exported(settings) if "/." not in f] == before
    again = items(db, run["id"])[1]
    assert (again.state, again.remote_id) == ("done", "kids/Ohne Album/1974-06-16_002.jpg")
    assert sha(settings.export_dir / (again.remote_id or "")) == again.file_sha256
    assert again.file_sha1 is not None and len(again.file_sha1) == 40  # one SHA-1, the current one


def test_the_earlier_builds_are_kept_newest_first_without_repeats() -> None:
    assert job.earlier_builds(None, None, "a") == []
    assert job.earlier_builds("a", None, "a") == []
    assert job.earlier_builds("a", None, "b") == ["a"]
    assert job.earlier_builds("b", ["a"], "b") == ["a"]  # a retry of the same bytes forgets nothing
    assert job.earlier_builds("b", ["a"], "a") == ["b"]
    assert job.earlier_builds("g", ["f", "e", "d", "c", "b", "a"], "h") == ["g", "f", "e", "d", "c"]


def test_unreachable_target_leaves_the_items_alone(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run = start(editor, target, [make.photo().id]).json()
    gone = settings.model_copy(update={"export_dir": settings.export_dir / "unplugged"})
    with pytest.raises(RetryLater) as later:
        job.run_batch(engine, gone, uuid.UUID(run["id"]))
    assert later.value.delay == job.UNREACHABLE_DELAY
    [item] = items(db, run["id"])
    assert (item.state, item.attempts, item.error) == ("waiting", 0, None)
    db.expire_all()
    waiting = db.get(ExportRun, uuid.UUID(run["id"]))
    assert waiting is not None and (waiting.state, waiting.error) == (
        "waiting",
        "export_dir_missing",
    )
    assert editor.get(f"/api/v1/exports/{run['id']}").json()["error"] == "export_dir_missing"
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is False
    assert items(db, run["id"])[0].state == "done"
    db.expire_all()
    assert db.get(ExportRun, uuid.UUID(run["id"])).error is None  # type: ignore[union-attr]
    assert editor.get(f"/api/v1/exports/{run['id']}").json()["error"] is None


def test_unreadable_key_waits_instead_of_failing(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreadable(*_: object) -> None:
        raise SecretUnreadable

    monkeypatch.setitem(REGISTRY, "immich", unreadable)
    row = ExportTarget(name="Immich", type="immich", settings={"url": "https://x.lan"}, secret=b"x")
    db.add(row)
    db.commit()
    run = start(editor, row, [make.photo().id]).json()
    with pytest.raises(RetryLater) as later:
        job.run_batch(engine, settings, uuid.UUID(run["id"]))
    assert later.value.delay == job.KEY_DELAY
    assert items(db, run["id"])[0].state == "waiting"
    db.expire_all()
    assert db.get(ExportRun, uuid.UUID(run["id"])).error == "target_key_unreadable"  # type: ignore[union-attr]


def test_unknown_target_type_waits(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delitem(REGISTRY, "immich")
    row = ExportTarget(name="Immich", type="immich", settings={"url": "https://x.lan"})
    db.add(row)
    db.commit()
    run = start(editor, row, [make.photo().id]).json()
    with pytest.raises(RetryLater):
        job.run_batch(engine, settings, uuid.UUID(run["id"]))
    assert items(db, run["id"])[0].state == "waiting"
    db.expire_all()
    assert db.get(ExportRun, uuid.UUID(run["id"])).error == "target_type_unavailable"  # type: ignore[union-attr]


def test_target_disabled_while_waiting_fails_the_rest(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run = start(editor, target, [make.photo().id, make.photo().id]).json()
    target.enabled = False
    db.commit()
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is False
    assert {(i.state, i.error) for i in items(db, run["id"])} == {("failed", "target_disabled")}
    assert editor.get(f"/api/v1/exports/{run['id']}").json()["state"] == "failed"
    assert exported(settings) == []


def test_failed_items_are_reported_and_can_be_retried(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good, bad = make.photo(), make.photo()
    real = build_export_file

    def flaky(db: Session, settings: Settings, photo: Photo, **kwargs: Any) -> Any:
        if photo.id == bad.id:
            raise ExportError("render_failed", "cannot decode")
        return real(db, settings, photo, **kwargs)

    monkeypatch.setattr(job, "build_export_file", flaky)
    run = start(editor, target, [good.id, bad.id]).json()
    run_all(engine, settings, run["id"])
    detail = editor.get(f"/api/v1/exports/{run['id']}").json()
    assert (detail["state"], detail["counts"]["done"], detail["counts"]["failed"]) == (
        "failed",
        1,
        1,
    )
    assert detail["failed"] == [
        {
            "photo_id": str(bad.id),
            "album_name": "Ohne Album",
            "file_name": "1974-06-16_002.jpg",
            "error": "render_failed",
            "attempts": 1,
        }
    ]
    assert len(exported(settings)) == 1
    monkeypatch.setattr(job, "build_export_file", real)

    nothing = editor.post(f"/api/v1/exports/{run['id']}/retry", json={"photo_ids": [str(good.id)]})
    assert (nothing.status_code, nothing.json()["detail"]) == (409, "nothing_to_retry")
    retried = editor.post(f"/api/v1/exports/{run['id']}/retry")
    assert retried.status_code == 200
    assert (retried.json()["state"], retried.json()["counts"]["waiting"]) == ("waiting", 1)
    assert retried.json()["finished_at"] is None
    assert db.scalar(select(func.count()).select_from(Job).where(Job.type == "export.run")) == 1
    run_all(engine, settings, run["id"])
    done = editor.get(f"/api/v1/exports/{run['id']}").json()
    assert (done["state"], done["counts"]["done"], done["failed"]) == ("done", 2, [])
    assert len(exported(settings)) == 2


def test_an_item_that_keeps_failing_is_given_up(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run = start(editor, target, [make.photo().id]).json()
    [item] = items(db, run["id"])
    item.attempts = job.MAX_ITEM_ATTEMPTS
    db.commit()
    run_all(engine, settings, run["id"])
    [item] = items(db, run["id"])
    assert (item.state, item.error) == ("failed", "too_many_attempts")
    assert exported(settings) == []


def test_a_photo_trashed_meanwhile_is_not_exported(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    keep, trashed = make.photo(), make.photo()
    run = start(editor, target, [keep.id, trashed.id]).json()
    trashed.deleted_at = now()
    db.commit()
    run_all(engine, settings, run["id"])
    states = {i.photo_id: (i.state, i.error) for i in items(db, run["id"])}
    assert states == {keep.id: ("done", None), trashed.id: ("failed", "photo_gone")}


def test_unknown_run(editor: TestClient) -> None:
    for call in (editor.get, lambda url: editor.post(url + "/retry")):
        assert call(f"/api/v1/exports/{uuid.uuid4()}").status_code == 404


def test_list_runs_newest_first_with_counts(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    first = start(editor, target, [make.photo().id]).json()
    second = start(editor, target, [make.photo().id, make.photo().id]).json()
    run_all(engine, settings, first["id"])
    listed = editor.get("/api/v1/exports").json()
    assert [r["id"] for r in listed] == [second["id"], first["id"]]
    assert listed[0]["counts"]["waiting"] == 2 and listed[1]["counts"]["done"] == 1
    assert "failed" not in listed[0]
    assert editor.get("/api/v1/exports?limit=1").json()[0]["id"] == second["id"]


# --- elsewhere -------------------------------------------------------------------------------


def test_exported_filter(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    sent, failed, never = make.photo(), make.photo(), make.photo()
    run = start(editor, target, [sent.id, failed.id]).json()
    run_all(engine, settings, run["id"])
    bad = next(i for i in items(db, run["id"]) if i.photo_id == failed.id)
    bad.state = "failed"
    db.commit()

    def ids(query: str) -> set[str]:
        page = editor.get(f"/api/v1/photos{query}").json()
        return {p["id"] for p in page["items"]}

    assert ids("?exported=true") == {str(sent.id)}
    assert ids("?exported=false") == {str(failed.id), str(never.id)}
    assert ids("") == {str(p.id) for p in (sent, failed, never)}


def test_purge_keeps_export_records_without_their_texts(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    gone, kept = make.photo(), make.photo()
    run = start(editor, target, [gone.id, kept.id]).json()
    run_all(engine, settings, run["id"])
    for row in items(db, run["id"]):
        row.error = "something"
    gone.deleted_at = now() - timedelta(days=40)
    db.commit()
    trash.purge_expired(db, settings.data_dir, now())
    rows = {i.photo_id: i for i in items(db, run["id"])}
    purged = rows[gone.id]
    assert (purged.state, purged.photo_version) == ("done", 1)
    assert (purged.album_name, purged.file_name, purged.remote_id, purged.error) == (None,) * 4
    assert rows[kept.id].file_name and rows[kept.id].remote_id and rows[kept.id].error
    assert db.get(Photo, gone.id) is None
    assert editor.get(f"/api/v1/exports/{run['id']}").json()["counts"]["done"] == 2


def test_viewers_cannot_export(
    client: TestClient, login_as: Callable[[str], TestClient], target: ExportTarget, make: Maker
) -> None:
    viewer = login_as("viewer")
    photo = make.photo()
    assert start(viewer, target, [photo.id]).status_code == 403
    assert viewer.get("/api/v1/exports").status_code == 403
    assert viewer.get("/api/v1/targets").status_code == 403


def test_user_is_recorded(
    editor: TestClient, db: Session, target: ExportTarget, make: Maker
) -> None:
    run = start(editor, target, [make.photo().id]).json()
    row = db.get(ExportRun, uuid.UUID(run["id"]))
    user = db.scalars(select(User).where(User.username == "editor")).one()
    assert row is not None and row.started_by == user.id


# --- fix round 1 -----------------------------------------------------------------------------


def test_a_retry_while_the_job_is_ending_is_not_lost(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise ExportError("render_failed")

    monkeypatch.setattr(job, "build_export_file", broken)
    run = start(editor, target, [make.photo().id]).json()
    claimed = queue.claim(engine, "w", now())  # the job is running when its run ends
    assert claimed is not None
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is False
    db.expire_all()
    running = db.scalars(select(Job).where(Job.type == "export.run")).one()
    assert (running.state, running.dedupe_key) == ("running", None)
    monkeypatch.undo()
    retried = editor.post(f"/api/v1/exports/{run['id']}/retry")
    assert retried.status_code == 200
    db.expire_all()
    states = sorted(j.state for j in db.scalars(select(Job).where(Job.type == "export.run")))
    assert states == ["queued", "running"]


def test_retry_rescues_a_run_that_has_no_job(
    editor: TestClient, db: Session, target: ExportTarget, make: Maker
) -> None:
    run = start(editor, target, [make.photo().id]).json()
    db.execute(delete(Job))
    db.commit()
    retried = editor.post(f"/api/v1/exports/{run['id']}/retry")
    assert retried.status_code == 200
    assert db.scalar(select(func.count()).select_from(Job).where(Job.state == "queued")) == 1
    # a second click does not queue a second job
    assert editor.post(f"/api/v1/exports/{run['id']}/retry").status_code == 200
    assert db.scalar(select(func.count()).select_from(Job).where(Job.state == "queued")) == 1


def test_retry_on_a_disabled_target_is_refused_before_anything_changes(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run = start(editor, target, [make.photo().id]).json()
    target.enabled = False
    db.commit()
    job.run_batch(engine, settings, uuid.UUID(run["id"]))  # fails the item: target_disabled
    refused = editor.post(f"/api/v1/exports/{run['id']}/retry")
    assert (refused.status_code, refused.json()["detail"]) == (409, "target_disabled")
    assert items(db, run["id"])[0].state == "failed"


def test_target_going_away_during_an_item_waits_and_undoes_the_attempt(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down(*_: Any) -> Any:
        raise TargetUnreachable("share_gone", "the share went away")

    monkeypatch.setattr(FolderTarget, "send", down)
    run = start(editor, target, [make.photo().id, make.photo().id]).json()
    with pytest.raises(RetryLater) as later:
        job.run_batch(engine, settings, uuid.UUID(run["id"]))
    assert later.value.delay == job.UNREACHABLE_DELAY
    assert [(i.state, i.attempts, i.error) for i in items(db, run["id"])] == [
        ("waiting", 0, None)
    ] * 2
    db.expire_all()
    waiting = db.get(ExportRun, uuid.UUID(run["id"]))
    assert waiting is not None and (waiting.state, waiting.error) == ("waiting", "share_gone")
    monkeypatch.undo()
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is False
    assert [i.state for i in items(db, run["id"])] == ["done", "done"]


def test_a_bad_request_does_not_echo_what_was_sent(admin_client: TestClient) -> None:
    secret = "k" * 501
    response = admin_client.post(
        "/api/v1/targets",
        json={
            "name": "x",
            "type": "immich",
            "settings": {"url": "https://x.lan"},
            "api_key": secret,
        },
    )
    assert response.status_code == 422
    assert secret not in response.text
    assert response.json()["detail"][0]["loc"] == ["body", "api_key"]


def test_a_reclaimed_job_of_an_ended_run_does_nothing(
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run = start(editor, target, [make.photo().id]).json()
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is False
    before = exported(settings)
    [item] = items(db, run["id"])
    item.state = "waiting"
    db.commit()
    assert job.run_batch(engine, settings, uuid.UUID(run["id"])) is False
    assert items(db, run["id"])[0].state == "waiting"
    assert exported(settings) == before
    db.expire_all()
    assert db.get(ExportRun, uuid.UUID(run["id"])).state == "done"  # type: ignore[union-attr]


# --- parallel lanes ----------------------------------------------------------------------------


def folder_target(db: Session, subfolder: str, parallel: int) -> ExportTarget:
    row = ExportTarget(
        name=subfolder,
        type="folder",
        settings={"subfolder": subfolder, "parallel_exports": parallel},
    )
    db.add(row)
    db.commit()
    return row


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_state(db: Session, run_id: Any) -> tuple[str, str | None]:
    db.expire_all()
    run = db.get_one(ExportRun, uuid.UUID(str(run_id)))
    return run.state, run.error


def test_four_lanes_write_the_same_files_as_one(
    editor: TestClient, db: Session, make: Maker, engine: Engine, settings: Settings
) -> None:
    photos = [make.photo(rotation=90 if i % 2 else 0) for i in range(12)]
    for sub, lanes in (("seq", 1), ("par", 4)):
        run = start(editor, folder_target(db, sub, lanes), [p.id for p in photos]).json()
        run_all(engine, settings, run["id"])

    def files(sub: str) -> dict[str, str]:
        base = settings.export_dir / sub
        return {p.relative_to(base).as_posix(): sha(p) for p in base.rglob("*") if p.is_file()}

    assert files("par") == files("seq")
    assert len(files("par")) == 12


def test_exiftool_processes_are_closed_after_the_batch(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[ExifTool] = []

    class Recorded(ExifTool):
        def __init__(self, program: str) -> None:
            super().__init__(program)
            made.append(self)

    monkeypatch.setattr(job, "ExifTool", Recorded)
    ids = [make.photo().id for _ in range(6)]
    run_all(engine, settings, start(editor, folder_target(db, "k", 4), ids).json()["id"])
    assert 1 <= len(made) <= 4
    assert all(t.process is None for t in made)


def test_parallel_lanes_never_overwrite_existing_files(
    editor: TestClient, db: Session, make: Maker, engine: Engine, settings: Settings
) -> None:
    target = folder_target(db, "k", 4)
    run = start(editor, target, [make.photo().id for _ in range(8)]).json()
    planned = [i.file_name or "" for i in items(db, run["id"])]
    folder = settings.export_dir / "k" / "Ohne Album"
    folder.mkdir(parents=True)
    for name in planned[:3]:
        (folder / name).write_bytes(b"someone else's " + name.encode())
    run_all(engine, settings, run["id"])
    for name in planned[:3]:
        assert (folder / name).read_bytes() == b"someone else's " + name.encode()
    rows = items(db, run["id"])
    assert {r.state for r in rows} == {"done"}
    assert len({r.remote_id for r in rows}) == 8
    for r in rows:
        assert sha(settings.export_dir / (r.remote_id or "")) == r.file_sha256
    assert len(exported(settings)) == 11


def test_target_going_away_in_one_lane_waits_and_undoes_the_attempt(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = start(editor, folder_target(db, "k", 4), [make.photo().id for _ in range(8)]).json()
    real, calls, guard = FolderTarget.send, [], threading.Lock()

    def flaky(self: FolderTarget, *args: Any) -> Any:
        with guard:
            calls.append(1)
            third = len(calls) == 3
        if third:
            raise TargetUnreachable("export_dir_missing")
        return real(self, *args)

    monkeypatch.setattr(FolderTarget, "send", flaky)
    with pytest.raises(RetryLater):
        job.run_batch(engine, settings, uuid.UUID(run["id"]))
    rows = items(db, run["id"])
    assert "failed" not in {r.state for r in rows}
    assert all(r.attempts == 0 for r in rows if r.state == "waiting")
    assert any(r.state == "waiting" for r in rows)
    assert run_state(db, run["id"]) == ("waiting", "export_dir_missing")


def test_eight_lanes_on_one_database_finish_every_item(
    editor: TestClient, db: Session, make: Maker, engine: Engine, settings: Settings
) -> None:
    ids = [make.photo().id for _ in range(16)]
    run = start(editor, folder_target(db, "k", 8), ids).json()
    run_all(engine, settings, run["id"])
    assert {r.state for r in items(db, run["id"])} == {"done"}


def test_a_run_without_the_setting_uses_four_lanes() -> None:
    assert job.parallel_exports(ExportTarget(name="x", type="folder", settings={})) == 4
    too_many = ExportTarget(name="x", type="folder", settings={"parallel_exports": 99})
    assert job.parallel_exports(too_many) == 8


# --- what a lane holds, what a crash charges, what a failed check closes -----------------------


def test_no_write_lock_is_held_while_a_photo_is_built(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = [make.photo().id for _ in range(4)]
    run = start(editor, folder_target(db, "k", 2), ids).json()
    db.execute(update(Photo).values(version=Photo.version + 1))  # the photos changed since
    db.commit()
    if engine.dialect.name == "sqlite":  # the build below outlasts this wait for the write lock
        engine.dispose()
        event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA busy_timeout=300"))
    real = build_export_file

    def slow(db: Session, settings: Settings, photo: Photo, **kwargs: Any) -> Any:
        built = real(db, settings, photo, **kwargs)
        time.sleep(1)
        return built

    monkeypatch.setattr(job, "build_export_file", slow)
    run_all(engine, settings, run["id"])
    assert {i.state for i in items(db, run["id"])} == {"done"}
    assert {i.photo_version for i in items(db, run["id"])} == {2}


def test_a_failed_album_gives_each_item_its_own_error(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_space(self: FolderTarget, name: str, description: str | None = None) -> Any:
        raise OSError(errno.ENOSPC, "full")

    seen: list[Exception] = []
    real = FolderTarget.describe_error

    def record(self: FolderTarget, error: Exception) -> str:
        seen.append(error)
        return real(self, error)

    monkeypatch.setattr(FolderTarget, "prepare_album", no_space)
    monkeypatch.setattr(FolderTarget, "describe_error", record)
    ids = [make.photo().id for _ in range(3)]
    run = start(editor, folder_target(db, "k", 3), ids).json()
    run_all(engine, settings, run["id"])
    assert {(i.state, i.error) for i in items(db, run["id"])} == {("failed", "disk_full")}
    own = [error for error in seen if isinstance(error, TargetError)]
    assert len({id(error) for error in own}) == 3  # one shared instance would collect tracebacks


def test_a_client_that_fails_its_check_is_closed(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[bool] = []

    class Broken(FolderTarget):
        def check(self) -> None:
            raise RuntimeError("boom")

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setitem(REGISTRY, "folder", Broken)
    run = start(editor, folder_target(db, "k", 2), [make.photo().id]).json()
    with pytest.raises(RuntimeError):
        job.run_batch(engine, settings, uuid.UUID(run["id"]))
    assert closed == [True]


class Crash(BaseException):
    """What a killed worker is for the lanes: nothing catches it, nothing is undone."""


def test_items_left_charged_by_a_crash_are_tried_one_at_a_time(
    editor: TestClient,
    db: Session,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = [make.photo().id for _ in range(8)]
    run = start(editor, folder_target(db, "k", 4), ids).json()
    real = build_export_file
    meeting = threading.Barrier(4)
    crashing = [True]
    poison = items(db, run["id"])[0].photo_id
    running, widest, guard = [0], [0], threading.Lock()
    charged_ids: set[uuid.UUID] = set()

    def build(db: Session, settings: Settings, photo: Photo, **kwargs: Any) -> Any:
        if crashing[0]:
            meeting.wait(30)  # the four lanes are all in flight when the process dies
            raise Crash
        suspect = photo.id in charged_ids
        with guard:
            running[0] += suspect
            widest[0] = max(widest[0], running[0])
        try:
            if photo.id == poison:
                raise Crash
            time.sleep(0.2)
            return real(db, settings, photo, **kwargs)
        finally:
            with guard:
                running[0] -= suspect

    monkeypatch.setattr(job, "build_export_file", build)
    with pytest.raises(Crash):
        job.run_batch(engine, settings, uuid.UUID(run["id"]))
    charged = [i for i in items(db, run["id"]) if i.attempts]
    assert len(charged) == 4
    charged_ids.update(i.photo_id for i in charged)
    crashing[0] = False
    for _ in range(10):
        try:
            if not job.run_batch(engine, settings, uuid.UUID(run["id"])):
                break
        except Crash:
            continue
    states = {i.photo_id: (i.state, i.error) for i in items(db, run["id"])}
    assert states.pop(poison) == ("failed", "too_many_attempts")
    assert {state for state, _ in states.values()} == {"done"}
    assert widest[0] == 1  # what a crash may have charged runs alone, so only the culprit pays
