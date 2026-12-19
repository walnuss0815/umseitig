import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.photos.generate import generate_files
from umseitig.config import Settings
from umseitig.imports import importer
from umseitig.imports.importer import import_path, move_to_error, run_import_job
from umseitig.models import ImportSession, Job, PhotoSide, SourceFile, User
from umseitig.storage import formats


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return generate_files(tmp_path_factory.mktemp("files"))


def drop(settings: Settings, source: Path, name: str | None = None) -> Path:
    target = settings.import_dir / (name or source.name)
    shutil.copy(source, target)
    return target


def add_row(
    db: Session, path: Path, *, session_id: UUID | None = None, channel: str = "folder"
) -> SourceFile:
    stat = path.stat()
    row = SourceFile(
        session_id=session_id,
        channel=channel,
        original_name=path.name,
        source_path=str(path),
        source_size=stat.st_size,
        source_mtime=stat.st_mtime,
        state="ready",
    )
    db.add(row)
    db.commit()
    return row


def make_session(db: Session, user: User) -> UUID:
    session = ImportSession(
        user_id=user.id,
        kind="folder",
        pairing_mode="two_page",
        expects_envelope=False,
    )
    db.add(session)
    db.commit()
    return session.id


def jobs(db: Session) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).order_by(Job.created_at)))


def test_import_jpeg(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert row.state == "imported"
    assert row.page_count == 1
    assert row.stored_relpath is not None
    assert row.sha256 and row.media_type and row.size_bytes
    assert (settings.data_dir / row.stored_relpath).read_bytes() == test_photos["front"][
        0
    ].read_bytes()
    assert not source.exists()
    assert row.source_removed_at is not None
    (side,) = db.scalars(select(PhotoSide).where(PhotoSide.source_file_id == row.id))
    assert (side.kind, side.page_index, side.edit_version) == ("pending", 0, 0)
    assert side.width > 0 and side.height > 0
    assert side.is_blank is False


def test_multi_page_tiff(
    settings: Settings, engine: Engine, db: Session, files: dict[str, Path]
) -> None:
    source = drop(settings, files["tiff_3page"])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    sides = list(
        db.scalars(
            select(PhotoSide)
            .where(PhotoSide.source_file_id == row.id)
            .order_by(PhotoSide.page_index)
        )
    )
    assert [s.page_index for s in sides] == [0, 1, 2]
    db.refresh(row)
    assert row.page_count == 3


def test_jobs_enqueued_with_session(
    settings: Settings,
    engine: Engine,
    db: Session,
    make_user: Any,
    test_photos: dict[str, list[Path]],
) -> None:
    session_id = make_session(db, make_user("editor"))
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source, session_id=session_id)
    import_path(engine, settings, row.id, source, delete_source=True)
    sides = list(db.scalars(select(PhotoSide)))
    queued = jobs(db)
    previews = [j for j in queued if j.type == "previews.render"]
    assert {j.dedupe_key for j in previews} == {f"preview:{s.id}:0" for s in sides}
    assert previews[0].payload == {
        "relpath": row.stored_relpath,
        "side_id": str(sides[0].id),
        "edit_version": 0,
        "media_type": row.media_type,
        "page_index": 0,
    }
    (pairing,) = [j for j in queued if j.type == "pairing.update"]
    assert pairing.payload == {"session_id": str(session_id)}
    assert pairing.priority == 10


def test_crop_detection_is_queued_ahead_of_the_first_render(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    (side,) = db.scalars(select(PhotoSide))
    (detect,) = [j for j in jobs(db) if j.type == "crop.detect"]
    (render,) = [j for j in jobs(db) if j.type == "previews.render"]
    assert detect.dedupe_key == f"crop:{side.id}"
    assert detect.payload == {
        "relpath": row.stored_relpath,
        "side_id": str(side.id),
        "media_type": row.media_type,
        "page_index": 0,
    }
    assert detect.priority < render.priority


def test_pairing_job_without_session(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    (pairing,) = [j for j in jobs(db) if j.type == "pairing.update"]
    assert pairing.payload == {"source_file_id": str(row.id)}


def test_no_pairing_job_when_asked(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True, enqueue_pairing=False)
    assert sorted(j.type for j in jobs(db)) == ["crop.detect", "previews.render"]


@pytest.mark.parametrize(
    ("kind", "reason", "code"),
    [
        ("jpeg_truncated", "damaged or unreadable file", "unreadable"),
        ("pdf_password", "password-protected PDF", "password_protected"),
        ("heic_header", "HEIC is not supported yet", "heic_unsupported"),
        ("not_an_image", "file type not supported", "unsupported_type"),
    ],
)
def test_failures_move_to_error(
    settings: Settings,
    engine: Engine,
    db: Session,
    make_user: Any,
    files: dict[str, Path],
    kind: str,
    reason: str,
    code: str,
) -> None:
    session_id = make_session(db, make_user("editor"))
    source = drop(settings, files[kind])
    row = add_row(db, source, session_id=session_id)
    import_path(engine, settings, row.id, source, delete_source=True)
    moved = settings.import_dir / "_error" / source.name
    assert moved.read_bytes() == files[kind].read_bytes()
    assert moved.with_name(moved.name + ".txt").read_text().strip() == reason
    assert not source.exists()
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == ("failed", reason, code)
    assert row.source_removed_at is not None
    assert not list(db.scalars(select(PhotoSide)))
    assert [j.type for j in jobs(db)] == ["pairing.update"]


def test_too_large(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    settings.max_file_mb = 0
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "file is larger than the size limit",
        "too_large",
    )
    assert (settings.import_dir / "_error" / source.name).exists()


def test_crashed_decoder_is_unreadable(
    settings: Settings,
    engine: Engine,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    def crash(*_: Any, **__: Any) -> None:
        raise RuntimeError("child process died without a result")

    monkeypatch.setattr(importer, "inspect_file", crash)
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "damaged or unreadable file",
        "unreadable",
    )


def test_crash_message_does_not_make_a_timeout(
    settings: Settings,
    engine: Engine,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    def crash(*_: Any, **__: Any) -> None:
        raise RuntimeError("decoding timed out")

    monkeypatch.setattr(importer, "inspect_file", crash)
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert row.error_code == "unreadable"


def test_decoder_that_takes_too_long_has_its_own_code(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    settings.decode_timeout_seconds = 0  # no time at all
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "decoding took too long",
        "decode_timeout",
    )


def test_file_without_pages_fails(
    settings: Settings,
    engine: Engine,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    monkeypatch.setattr(importer, "inspect_file", lambda *_, **__: [])
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == ("failed", "file has no pages", "no_pages")
    assert (settings.import_dir / "_error" / source.name).exists() and not source.exists()
    assert not list(db.scalars(select(PhotoSide)))


def test_upload_failure_deletes_temp_file(
    settings: Settings, engine: Engine, db: Session, files: dict[str, Path]
) -> None:
    source = drop(settings, files["not_an_image"])
    row = add_row(db, source, channel="upload")
    import_path(engine, settings, row.id, source, delete_source=True)
    assert not source.exists()
    assert not (settings.import_dir / "_error").exists()
    db.refresh(row)
    assert row.state == "failed"


def test_move_to_error_collisions(tmp_path: Path) -> None:
    import_dir = tmp_path / "import"
    import_dir.mkdir()
    finals = []
    for text in ("one", "two", "three"):
        source = import_dir / "scan.jpg"
        source.write_text(text)
        finals.append(move_to_error(import_dir, source, f"reason {text}"))
    assert [p.name for p in finals] == ["scan.jpg", "scan-1.jpg", "scan-2.jpg"]
    assert [p.read_text() for p in finals] == ["one", "two", "three"]
    assert finals[1].with_name("scan-1.jpg.txt").read_text().strip() == "reason two"
    assert not (import_dir / "scan.jpg").exists()


def test_job_deletes_leftover_source_of_imported_row(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=False)
    assert source.exists()
    sides_before = len(list(db.scalars(select(PhotoSide))))
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    assert not source.exists()
    assert len(list(db.scalars(select(PhotoSide)))) == sides_before


def test_job_keeps_changed_source_of_imported_row(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=False)
    source.write_bytes(source.read_bytes() + b"x")
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    assert source.exists()


def test_job_imports_ready_row(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    db.refresh(row)
    assert row.state == "imported"
    assert not source.exists()


def test_job_finishes_move_of_failed_row(
    settings: Settings, engine: Engine, db: Session, files: dict[str, Path]
) -> None:
    source = drop(settings, files["not_an_image"])
    row = add_row(db, source)
    row.state = "failed"
    row.error = "file type not supported"
    db.commit()
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    moved = settings.import_dir / "_error" / source.name
    assert moved.exists() and not source.exists()
    assert moved.with_name(moved.name + ".txt").read_text().strip() == "file type not supported"


def test_source_that_grows_is_kept_and_looked_at_again(
    settings: Settings,
    engine: Engine,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    row.stable_passes = 2
    db.commit()
    real = formats.inspect_file

    def grow(*args: Any, **kwargs: Any) -> Any:
        with source.open("ab") as file:
            file.write(b"more pages")
        return real(*args, **kwargs)

    monkeypatch.setattr(importer, "inspect_file", grow)
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert source.exists()
    assert row.state == "seen"
    assert row.stable_passes == 0
    assert row.source_size == source.stat().st_size
    assert row.source_mtime == source.stat().st_mtime
    assert row.page_count is None
    assert not list(db.scalars(select(PhotoSide)))
    assert jobs(db) == []


def test_recovery_keeps_a_different_file_with_the_same_stat(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=False)
    stat = source.stat()
    source.write_bytes(b"x" * stat.st_size)
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert source.stat().st_mtime == row.source_mtime
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    assert source.exists()


def test_recovery_leaves_a_file_that_was_removed_and_came_back(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    import_path(engine, settings, row.id, source, delete_source=False)
    row.source_removed_at = datetime.now(UTC)  # imported and deleted; this copy is a new file
    db.commit()
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    assert source.exists()


def test_vanished_source_fails_the_row(
    settings: Settings, engine: Engine, db: Session, make_user: Any
) -> None:
    session_id = make_session(db, make_user("editor"))
    source = settings.import_dir / "gone.jpg"
    source.write_bytes(b"x")
    row = add_row(db, source, session_id=session_id)
    source.unlink()
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "file disappeared before import",
        "disappeared",
    )
    assert row.source_removed_at is not None
    assert not (settings.import_dir / "_error").exists()
    assert [j.type for j in jobs(db)] == ["pairing.update"]


def test_unreadable_source_fails_the_row(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can read anything")
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    source.chmod(0)
    run_import_job(engine, settings, {"source_file_id": str(row.id)})
    db.refresh(row)
    assert (row.state, row.error, row.error_code) == (
        "failed",
        "file could not be read",
        "read_error",
    )
    assert (settings.import_dir / "_error" / source.name).exists()


def test_row_the_watcher_gave_up_on_is_not_imported(
    settings: Settings, engine: Engine, db: Session, test_photos: dict[str, list[Path]]
) -> None:
    source = drop(settings, test_photos["front"][0])
    row = add_row(db, source)
    row.state = "failed"
    db.commit()
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert row.state == "failed"
    assert source.exists()


def test_unreadable_source_that_is_still_growing_is_looked_at_again(
    settings: Settings, engine: Engine, db: Session, files: dict[str, Path]
) -> None:
    source = drop(settings, files["jpeg_truncated"])
    row = add_row(db, source)  # records the stat the watcher saw
    with source.open("ab") as file:
        file.write(b"the writer is not done")
    import_path(engine, settings, row.id, source, delete_source=True)
    db.refresh(row)
    assert (row.state, row.error, row.stable_passes) == ("seen", None, 0)
    assert (row.source_size, row.source_mtime) == (source.stat().st_size, source.stat().st_mtime)
    assert source.exists() and row.source_removed_at is None
    assert not (settings.import_dir / "_error").exists()
    assert jobs(db) == []
