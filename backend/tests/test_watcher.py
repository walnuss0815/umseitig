import errno
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from tests.test_worker_kill import wait_for
from umseitig.config import Settings
from umseitig.imports import watcher
from umseitig.imports.folders import FOLDER_ERRORS_KEY
from umseitig.imports.importer import run_import_job
from umseitig.imports.watcher import (
    NEVER_READY,
    WATCHER_LOCK,
    _first_sighting,
    _follow,
    run_watcher,
    scan_once,
)
from umseitig.jobs.locks import acquire_lock
from umseitig.models import AppSetting, ImportSession, Job, SourceFile, User
from umseitig.storage.originals import sha256_file

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
PASS = timedelta(seconds=3)

needs_permissions = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")


class Watch:
    def __init__(self, engine: Engine, settings: Settings, db: Session) -> None:
        self.engine, self.settings, self.db = engine, settings, db
        self.passes = 0
        self.ran: set[object] = set()

    def scan(self, times: int = 1, *, jobs: bool = True) -> None:
        for _ in range(times):
            scan_once(self.engine, self.settings, T0 + self.passes * PASS)
            self.passes += 1
            if jobs:
                self.run_jobs()

    def run_jobs(self) -> None:
        self.db.expire_all()
        for job in self.db.scalars(select(Job).where(Job.type == "import.file")):
            if job.id not in self.ran:
                self.ran.add(job.id)
                run_import_job(self.engine, self.settings, job.payload)
                job.state = "done"
                self.db.commit()

    def rows(self) -> list[SourceFile]:
        self.db.expire_all()
        return list(self.db.scalars(select(SourceFile).order_by(SourceFile.created_at)))

    def folder(self, name: str | None = None) -> Path:
        return self.settings.import_dir / name if name else self.settings.import_dir


@pytest.fixture
def watch(engine: Engine, settings: Settings, db: Session) -> Watch:
    settings.stable_seconds = 0  # the passes below are 3 s apart
    return Watch(engine, settings, db)


@pytest.fixture
def photo(test_photos: dict[str, list[Path]]) -> Path:
    return test_photos["front"][0]


def drop(folder: Path, source: Path, name: str | None = None) -> Path:
    target = folder / (name or source.name)
    shutil.copy(source, target)
    return target


def start_session(db: Session, user: User, state: str = "active") -> ImportSession:
    session = ImportSession(
        user_id=user.id, kind="folder", pairing_mode="two_page", expects_envelope=False, state=state
    )
    db.add(session)
    db.commit()
    return session


def test_file_in_user_folder_joins_the_session(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    user = make_user("editor", username="alice")
    session = start_session(db, user)
    watch.scan()
    drop(watch.folder("alice"), photo)
    watch.scan()
    (row,) = watch.rows()
    assert (row.session_id, row.imported_by, row.channel) == (session.id, user.id, "folder")
    assert (row.state, row.original_name, row.first_seen_at) == ("seen", photo.name, T0 + PASS)
    db.refresh(session)
    assert session.last_file_at == T0 + PASS


def test_stopping_session_still_takes_files(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    session = start_session(db, make_user("editor", username="alice"), "stopping")
    watch.scan()
    drop(watch.folder("alice"), photo)
    watch.scan()
    assert watch.rows()[0].session_id == session.id


def test_file_without_session_has_only_the_user(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    user = make_user("editor", username="alice")
    start_session(db, user, "closed")
    watch.scan()
    drop(watch.folder("alice"), photo)
    watch.scan()
    (row,) = watch.rows()
    assert (row.session_id, row.imported_by) == (None, user.id)


def test_main_folder_has_neither(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    start_session(db, make_user("editor", username="alice"))
    drop(watch.folder(), photo)
    watch.scan()
    (row,) = watch.rows()
    assert (row.session_id, row.imported_by) == (None, None)


def test_ignored_files(watch: Watch, make_user: Callable[..., User], photo: Path) -> None:
    make_user("editor", username="alice")
    watch.scan()
    for name in (".hidden.jpg", "a.part", "b.TMP"):
        drop(watch.folder("alice"), photo, name)
    for sub in ("_error", "alice", "nobody"):
        (watch.folder() / sub).mkdir(exist_ok=True)
    drop(watch.folder("_error"), photo)
    drop(watch.folder("nobody"), photo)
    watch.scan(4)
    assert watch.rows() == []


def test_symlinks_are_ignored(
    watch: Watch, make_user: Callable[..., User], photo: Path, tmp_path: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = drop(outside, photo)
    link = watch.folder("alice") / "link.jpg"
    link.symlink_to(target)
    (watch.folder("alice") / "linked_dir").symlink_to(outside, target_is_directory=True)
    watch.scan(5)
    assert watch.rows() == []
    assert link.is_symlink()
    assert target.exists()


def test_folder_is_created_for_active_users_only(
    watch: Watch, make_user: Callable[..., User], db: Session
) -> None:
    make_user("editor", username="alice")
    bob = make_user("editor", username="bob")
    bob.disabled_at = T0
    db.commit()
    watch.scan()
    assert watch.folder("alice").is_dir()
    assert not watch.folder("bob").exists()


def test_disabled_user_folder_ignored(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    bob = make_user("editor", username="bob")
    bob.disabled_at = T0
    db.commit()
    watch.folder("bob").mkdir()
    drop(watch.folder("bob"), photo)
    watch.scan(4)
    assert watch.rows() == []
    assert (watch.folder("bob") / photo.name).exists()


def test_complete_file_is_imported_after_two_stable_passes(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan(2)
    assert watch.rows()[0].state == "seen"
    assert source.exists()
    watch.scan()
    (row,) = watch.rows()
    assert row.state == "imported"
    assert not source.exists()


def test_growing_file_waits(watch: Watch, make_user: Callable[..., User], photo: Path) -> None:
    make_user("editor", username="alice")
    watch.scan()
    data = photo.read_bytes()
    source = watch.folder("alice") / "slow.jpg"
    for part in (1, 2, 3):  # size changes on passes 1-3
        source.write_bytes(data[: len(data) * part // 4])
        watch.scan()
        (row,) = watch.rows()
        assert (row.state, row.stable_passes) == ("seen", 0)
    source.write_bytes(data)
    watch.scan()
    assert watch.rows()[0].stable_passes == 0
    watch.scan()
    assert watch.rows()[0].state == "seen"
    watch.scan()
    (row,) = watch.rows()
    assert row.state == "imported"
    assert row.size_bytes == len(data)


def test_file_must_stay_unchanged_for_the_stable_time(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.settings.stable_seconds = 30
    watch.scan()
    source = drop(watch.folder("alice"), photo)  # a stalled upload looks like this
    watch.scan(8)  # first seen at 3 s, unchanged since: 21 s
    assert [(r.state, r.stable_passes) for r in watch.rows()] == [("seen", 7)]
    assert source.exists()
    watch.scan(2)  # 27 s
    assert watch.rows()[0].state == "seen"
    watch.scan()  # 30 s
    assert watch.rows()[0].state == "imported"
    assert not source.exists()


def test_empty_file_is_never_ready(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = watch.folder("alice") / "scan.jpg"
    source.touch()
    watch.scan(5)
    assert [(r.state, r.stable_passes) for r in watch.rows()] == [("seen", 4)]
    source.write_bytes(photo.read_bytes())  # the upload goes on
    watch.scan(4)
    assert watch.rows()[0].state == "imported"

    other = watch.folder("alice") / "never.jpg"
    other.touch()
    watch.scan(3)
    scan_once(watch.engine, watch.settings, T0 + 13 * PASS + NEVER_READY)
    row = watch.rows()[-1]
    assert (row.state, row.error, row.error_code) == ("failed", "file is empty", "empty_file")
    assert (watch.folder("_error") / "never.jpg").exists()


def test_same_name_again_is_new_file(
    watch: Watch, make_user: Callable[..., User], test_photos: dict[str, list[Path]]
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    first = drop(watch.folder("alice"), test_photos["front"][0], "scan.jpg")
    watch.scan(3)
    assert not first.exists()
    second = drop(watch.folder("alice"), test_photos["front"][1], "scan.jpg")
    watch.scan(3)
    assert not second.exists()
    rows = watch.rows()
    assert [r.state for r in rows] == ["imported", "imported"]
    assert rows[0].sha256 != rows[1].sha256


STAMP = 1_700_000_000_123_456_789  # ns, so a copy can carry exactly the same mtime


def drop_stamped(folder: Path, source: Path, name: str, content: bytes | None = None) -> Path:
    target = drop(folder, source, name)
    if content is not None:
        target.write_bytes(content)
    os.utime(target, ns=(STAMP, STAMP))
    return target


def test_recopy_of_an_imported_file_is_imported_again(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop_stamped(watch.folder("alice"), photo, "scan.jpg")
    watch.scan(3)
    assert not source.exists()
    # Explorer, `cp -p` or rsync -t bring the same bytes back with the same path, size and mtime:
    # the library keeps duplicates for review, so it is imported again
    drop_stamped(watch.folder("alice"), photo, "scan.jpg")
    watch.scan(3)
    assert not source.exists()
    rows = watch.rows()
    assert [r.state for r in rows] == ["imported", "imported"]
    assert rows[0].sha256 == rows[1].sha256
    assert not (watch.folder("_error")).exists()


def test_imported_leftover_is_removed_without_a_new_row(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop_stamped(watch.folder("alice"), photo, "scan.jpg")
    watch.scan(3, jobs=False)
    row = watch.rows()[0]
    # crash after the commit, and the job ran out of attempts: the file is still there
    row.state, row.sha256 = "imported", sha256_file(source)
    watch.db.commit()
    watch.scan(2, jobs=False)
    assert not source.exists()
    assert len(watch.rows()) == 1


def test_same_stat_but_other_content_is_a_new_file(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    data = photo.read_bytes()
    source = drop_stamped(watch.folder("alice"), photo, "scan.jpg")
    watch.scan(3)
    assert not source.exists()
    other = bytearray(data)
    other[len(data) // 2] ^= 0xFF  # same size, same mtime, other bytes
    drop_stamped(watch.folder("alice"), photo, "scan.jpg", bytes(other))
    watch.scan(3)
    rows = watch.rows()
    assert len(rows) == 2
    assert rows[0].sha256 != rows[1].sha256
    assert [r.state for r in rows] == ["imported", "imported"]


def test_file_returning_after_it_disappeared_is_imported(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop_stamped(watch.folder("alice"), photo, "scan.jpg")
    watch.scan()
    source.unlink()
    watch.scan()
    (row,) = watch.rows()
    assert (row.state, row.error, row.error_code) == ("failed", "file disappeared", "disappeared")
    assert row.source_removed_at is not None
    drop_stamped(watch.folder("alice"), photo, "scan.jpg")  # e.g. a share that hiccuped
    watch.scan(3)
    assert [r.state for r in watch.rows()] == ["failed", "imported"]


def test_file_moved_back_from_error_is_imported(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop_stamped(watch.folder("alice"), photo, "scan.jpg")
    stat = source.stat()
    db.add(
        SourceFile(
            channel="folder",
            original_name=source.name,
            source_path=str(source),
            source_size=stat.st_size,
            source_mtime=stat.st_mtime,
            state="failed",
            error="damaged or unreadable file",
            source_removed_at=T0,  # the importer moved it to _error; the user moved it back
        )
    )
    db.commit()
    watch.scan(3)
    assert [r.state for r in watch.rows()] == ["failed", "imported"]
    assert not source.exists()
    assert not (watch.folder("_error")).exists()


def test_failed_row_with_file_left_is_moved_again(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    stat = source.stat()
    db.add(
        SourceFile(
            channel="folder",
            original_name=source.name,
            source_path=str(source),
            source_size=stat.st_size,
            source_mtime=stat.st_mtime,
            state="failed",
            error="import failed repeatedly",
        )
    )
    db.commit()
    watch.scan(3)
    assert len(watch.rows()) == 1
    assert not source.exists()
    assert watch.rows()[0].source_removed_at is not None
    moved = watch.folder("_error") / photo.name
    assert moved.with_name(moved.name + ".txt").read_text().strip() == "import failed repeatedly"

    drop(watch.folder("alice"), photo).write_bytes(photo.read_bytes() + b"\0")  # same name
    watch.scan(3)
    assert [r.state for r in watch.rows()] == ["failed", "imported"]


@needs_permissions
def test_never_ready_file_goes_to_error(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    source.chmod(0)
    watch.scan(3)
    assert watch.rows()[0].state == "seen"
    scan_once(watch.engine, watch.settings, T0 + 3 * PASS + NEVER_READY)
    (row,) = watch.rows()
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "file did not become readable",
        "never_readable",
    )
    assert not source.exists()
    moved = watch.folder("_error") / photo.name
    assert moved.exists()
    assert moved.with_name(moved.name + ".txt").read_text().strip() == row.error


@needs_permissions
def test_unwritable_folder_is_skipped_and_reported(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    folder = watch.folder("alice")
    source = drop(folder, photo)
    folder.chmod(0o500)
    try:
        watch.scan(4)
        assert watch.rows() == []
        assert source.exists()
        db.expire_all()
        setting = db.get(AppSetting, FOLDER_ERRORS_KEY)
        assert setting is not None
        assert list(setting.value) == ["import/alice"]
    finally:
        folder.chmod(0o700)
    watch.scan()
    db.expire_all()
    assert db.get(AppSetting, FOLDER_ERRORS_KEY).value == {}  # type: ignore[union-attr]
    assert len(watch.rows()) == 1


@needs_permissions
def test_folder_error_reaches_the_session_screen(
    watch: Watch, client: TestClient, login_as: Callable[[str], TestClient]
) -> None:
    login_as("editor")
    session = client.post(
        "/api/v1/sessions",
        json={"album_name": "Holiday", "pairing_mode": "two_page", "expects_envelope": False},
    ).json()
    watch.scan()
    folder = watch.folder("editor")
    folder.chmod(0o500)
    try:
        watch.scan()
        assert client.get(f"/api/v1/sessions/{session['id']}").json()["folder_error"] is not None
    finally:
        folder.chmod(0o700)


def test_disappeared_file_fails(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    user = make_user("editor", username="alice")
    session = start_session(db, user)
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan()
    source.unlink()
    watch.scan()
    (row,) = watch.rows()
    assert (row.state, row.error, row.error_code) == ("failed", "file disappeared", "disappeared")
    assert row.session_id == session.id
    db.expire_all()
    pairing = [j for j in db.scalars(select(Job)) if j.type == "pairing.update"]
    assert [j.payload for j in pairing] == [{"session_id": str(session.id)}]


def test_ready_file_that_disappears_fails(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan(2)
    watch.scan(jobs=False)
    assert watch.rows()[0].state == "ready"
    source.unlink()
    watch.scan()
    assert watch.rows()[0].state == "failed"


def test_row_set_back_to_seen_is_followed_again(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan(2)
    watch.scan(jobs=False)
    (row,) = watch.rows()
    assert row.state == "ready"
    # what the import job does when it finds the file changed
    source.write_bytes(photo.read_bytes() + b"\0")
    stat = source.stat()
    row.state, row.stable_passes = "seen", 0
    row.source_size, row.source_mtime = stat.st_size, stat.st_mtime
    db.commit()
    watch.run_jobs()  # the job that was already queued finds nothing to do
    watch.scan(2)
    (row,) = watch.rows()
    assert row.state == "imported"
    assert row.size_bytes == stat.st_size


def test_ready_row_whose_import_job_gave_up_fails(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    session = start_session(db, make_user("editor", username="alice"))
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan(3, jobs=False)
    (row,) = watch.rows()
    assert row.state == "ready"
    watch.scan(jobs=False)  # the job is still queued: nothing to do
    assert watch.rows()[0].state == "ready"

    job = db.scalars(select(Job).where(Job.type == "import.file")).one()
    job.state = "failed"
    db.commit()
    watch.scan(jobs=False)

    (row,) = watch.rows()
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "import failed repeatedly",
        "import_failed_repeatedly",
    )
    assert not source.exists()
    moved = watch.folder("_error") / photo.name
    assert moved.with_name(moved.name + ".txt").read_text().strip() == row.error
    pairing = [j for j in db.scalars(select(Job)) if j.type == "pairing.update"]
    assert [j.payload for j in pairing] == [{"session_id": str(session.id)}]


def test_changed_file_is_re_enqueued_after_the_importer_reset_it(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan(3, jobs=False)
    (row,) = watch.rows()
    assert row.state == "ready"
    source.write_bytes(photo.read_bytes() + b"\0")  # still being written when the job looks
    watch.run_jobs()  # the importer sends the row back to seen
    (row,) = watch.rows()
    assert (row.state, row.stable_passes) == ("seen", 0)
    assert source.exists()
    row.last_change_at = T0  # the importer stamped real time; the passes here run on T0 time
    watch.db.commit()
    watch.scan(jobs=False)
    assert watch.rows()[0].state == "seen"
    watch.scan(jobs=False)
    assert watch.rows()[0].state == "ready"
    import_jobs = [j for j in watch.db.scalars(select(Job)) if j.type == "import.file"]
    assert [j.state for j in import_jobs].count("queued") == 1
    watch.run_jobs()
    (row,) = watch.rows()
    assert row.state == "imported"
    assert row.size_bytes == len(photo.read_bytes()) + 1
    assert not source.exists()


def test_watcher_writes_only_to_the_row_state_it_read(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    watch.scan(2)
    stale = db.scalars(select(SourceFile)).one()
    db.expunge(stale)
    assert (stale.state, stale.stable_passes) == ("seen", 1)
    stat = source.stat()

    # the importer moved the row on: it is no longer the row the watcher read
    row = db.scalars(select(SourceFile)).one()
    row.state = "imported"
    db.commit()
    with Session(watch.engine) as other:
        _follow(other, watch.settings, T0, stale, stat)
    assert watch.rows()[0].state == "imported"
    assert not [j for j in db.scalars(select(Job)) if j.type == "import.file"]

    # the importer reset the row to a new size: the watcher's old view must not count it stable
    row = db.scalars(select(SourceFile)).one()
    row.state, row.stable_passes, row.source_size = "seen", 0, stat.st_size + 1
    db.commit()
    with Session(watch.engine) as other:
        _follow(other, watch.settings, T0, stale, stat)
    (row,) = watch.rows()
    assert (row.state, row.stable_passes, row.source_size) == ("seen", 0, stat.st_size + 1)


def test_two_first_sightings_of_one_path_make_one_row(
    watch: Watch, make_user: Callable[..., User], photo: Path
) -> None:
    user = make_user("editor", username="alice")
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    stat = source.stat()
    # a second worker, whose lock lease ran out mid-pass, sees the same file as new
    for _ in range(2):
        with Session(watch.engine) as other:
            _first_sighting(other, watch.settings, T0, str(source), stat, user.id)
    assert len(watch.rows()) == 1
    watch.scan(2)
    assert [r.state for r in watch.rows()] == ["imported"]


def test_file_seen_as_the_session_closes_follows_the_no_session_path(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    user = make_user("editor", username="alice")
    session = start_session(db, user)
    watch.scan()
    source = drop(watch.folder("alice"), photo)
    stat = source.stat()
    with Session(watch.engine) as other:
        read = other.scalar

        def read_then_close(*args: Any, **kwargs: Any) -> Any:
            result = read(*args, **kwargs)
            with Session(watch.engine) as closer, closer.begin():
                closer.get_one(ImportSession, session.id).state = "closed"
            return result

        other.scalar = read_then_close  # type: ignore[method-assign]
        _first_sighting(other, watch.settings, T0, str(source), stat, user.id)
    (row,) = watch.rows()
    assert (row.session_id, row.imported_by) == (None, user.id)
    db.refresh(session)
    assert session.last_file_at is None


def test_pass_stops_when_its_time_budget_is_used(
    watch: Watch, make_user: Callable[..., User], photo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    for index in range(3):
        drop(watch.folder("alice"), photo, f"scan{index}.jpg")
    monkeypatch.setattr(watcher, "LOCK_TTL", timedelta(0))  # no time at all: one file per pass
    watch.scan()
    assert len(watch.rows()) == 1
    watch.scan(2)
    assert len(watch.rows()) == 3
    watch.scan(4)  # still no time: the vanished-file check must not misfire on skipped files
    assert "failed" not in [r.state for r in watch.rows()]
    monkeypatch.undo()
    watch.scan(3)
    assert [r.state for r in watch.rows()] == ["imported"] * 3


def test_pass_cost_does_not_grow_with_the_library(
    watch: Watch, make_user: Callable[..., User], db: Session, photo: Path
) -> None:
    make_user("editor", username="alice")
    watch.scan()
    db.add_all(
        SourceFile(
            channel="folder",
            original_name=f"old{n}.jpg",
            source_path=f"/elsewhere/old{n}.jpg",
            source_size=n,
            source_mtime=float(n),
            state="imported",
            sha256="0" * 64,
        )
        for n in range(2000)
    )
    db.commit()
    for index in range(50):
        drop(watch.folder("alice"), photo, f"new{index}.jpg")
    statements: list[str] = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(watch.engine, "before_cursor_execute", listener)
    try:
        watch.scan(jobs=False)
        first = len(statements)
        watch.scan(jobs=False)
        second = len(statements) - first
    finally:
        event.remove(watch.engine, "before_cursor_execute", listener)
    assert len(watch.rows()) == 2050
    assert first < 50 * 8
    assert second < 50 * 8


def test_folder_that_cannot_be_read_reports_no_os_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: Path) -> Any:
        raise OSError(errno.EIO, "disk exploded at /secret")

    monkeypatch.setattr(os, "scandir", broken)
    errors: dict[str, str] = {}
    assert watcher._list_folder(tmp_path, "import", errors) is None
    assert errors == {"import": "folder cannot be read"}


# --- the loop ----------------------------------------------------------------------------------


def start_watcher(settings: Settings) -> tuple[threading.Event, threading.Thread]:
    stop = threading.Event()
    thread = threading.Thread(target=run_watcher, args=(settings, stop, "w"), daemon=True)
    thread.start()
    return stop, thread


@pytest.fixture
def running() -> Iterator[list[tuple[threading.Event, threading.Thread]]]:
    watchers: list[tuple[threading.Event, threading.Thread]] = []
    yield watchers
    for stop, _ in watchers:
        stop.set()
    for _, thread in watchers:
        thread.join(10)


def count_rows(db: Session) -> int:
    db.expire_all()
    return len(list(db.scalars(select(SourceFile))))


def test_an_event_wakes_the_scan_at_once(
    engine: Engine,
    settings: Settings,
    db: Session,
    photo: Path,
    running: list[tuple[threading.Event, threading.Thread]],
) -> None:
    settings.poll_seconds, settings.stable_seconds = 30, 600  # only an event explains a fast pickup
    running.append(start_watcher(settings))
    time.sleep(1)  # the first scan and the watch are up
    started = time.monotonic()
    drop(settings.import_dir, photo)
    wait_for("the first sighting", lambda: count_rows(db) == 1, 5)
    assert time.monotonic() - started < 2


def test_a_folder_made_after_the_start_is_watched_too(
    engine: Engine,
    settings: Settings,
    db: Session,
    photo: Path,
    make_user: Callable[..., User],
    running: list[tuple[threading.Event, threading.Thread]],
) -> None:
    settings.poll_seconds, settings.stable_seconds = 30, 600
    user = make_user("editor", username="late")
    running.append(start_watcher(settings))
    time.sleep(1)
    folder = settings.import_dir / "late"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()  # made (again) after the start
    time.sleep(0.5)
    started = time.monotonic()
    drop(folder, photo)
    wait_for("the sighting in the new folder", lambda: count_rows(db) == 1, 5)
    assert time.monotonic() - started < 2
    assert db.scalars(select(SourceFile)).one().imported_by == user.id


def test_scans_follow_events_pending_files_and_the_full_scan(
    engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop, calls, pending = threading.Event(), [], [False, False, True, False]

    def fake_scan(*a: Any) -> bool:
        calls.append(1)
        return pending.pop(0)

    monkeypatch.setattr(watcher, "scan_once", fake_scan)

    def fake_watch(*a: Any, **k: Any) -> Iterator[set[tuple[int, str]]]:
        yield from (set(), {(1, "x")}, set(), set())
        stop.set()

    monkeypatch.setattr(watcher, "watch", fake_watch)
    run_watcher(settings, stop, "w")
    # the start; the first timeout, as a file may have come while the watch was set up; the event;
    # the timeout right after a pending pass. The other idle timeouts scan nothing.
    assert len(calls) == 4
    monkeypatch.setattr(watcher, "FULL_SCAN", timedelta(0))
    stop.clear()
    calls.clear()
    pending[:] = [False] * 5
    run_watcher(settings, stop, "w")
    assert len(calls) == 5  # with the full scan due, every timeout scans


def test_the_first_timeout_scans_for_files_that_came_during_the_setup(
    engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop, calls = threading.Event(), []

    def fake_scan(*a: Any) -> bool:
        calls.append(1)
        return False  # the start found nothing

    def fake_watch(*a: Any, **k: Any) -> Iterator[set[tuple[int, str]]]:
        yield set()
        stop.set()

    monkeypatch.setattr(watcher, "scan_once", fake_scan)
    monkeypatch.setattr(watcher, "watch", fake_watch)
    run_watcher(settings, stop, "w")
    assert len(calls) == 2


def test_the_holder_keeps_the_lock_while_idle(
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    running: list[tuple[threading.Event, threading.Thread]],
) -> None:
    settings.poll_seconds = 1
    monkeypatch.setattr(watcher, "LOCK_TTL", timedelta(seconds=2.5))
    running.append(start_watcher(settings))
    time.sleep(4)  # longer than the lock lives: only renewing it keeps it
    taken = acquire_lock(engine, WATCHER_LOCK, "other", timedelta(seconds=30), datetime.now(UTC))
    assert taken is False


def test_polling_setting_never_starts_the_watch(
    engine: Engine,
    settings: Settings,
    db: Session,
    photo: Path,
    monkeypatch: pytest.MonkeyPatch,
    running: list[tuple[threading.Event, threading.Thread]],
) -> None:
    settings.import_polling, settings.poll_seconds, settings.stable_seconds = True, 1, 600

    def forbidden(*a: Any, **k: Any) -> None:
        pytest.fail("watch started")

    monkeypatch.setattr(watcher, "watch", forbidden)
    running.append(start_watcher(settings))
    drop(settings.import_dir, photo)
    wait_for("the polled sighting", lambda: count_rows(db) == 1, 5)


def test_no_inotify_falls_back_to_polling(
    engine: Engine,
    settings: Settings,
    db: Session,
    photo: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    running: list[tuple[threading.Event, threading.Thread]],
) -> None:
    settings.poll_seconds, settings.stable_seconds = 1, 600

    def broken(*a: Any, **k: Any) -> None:
        raise OSError(errno.ENOSPC, "OS file watch limit reached")

    monkeypatch.setattr(watcher, "watch", broken)
    running.append(start_watcher(settings))
    drop(settings.import_dir, photo)
    wait_for("the polled sighting", lambda: count_rows(db) == 1, 5)
    assert "checking it every" in caplog.text
