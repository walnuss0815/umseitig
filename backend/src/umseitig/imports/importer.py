import logging
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from umseitig.config import Settings, get_settings
from umseitig.db import make_engine
from umseitig.imports.folders import (
    GONE_BEFORE_IMPORT,
    NO_PAGES,
    NOT_SUPPORTED,
    READ_ERROR,
    TIMED_OUT,
    TOO_LARGE,
    UNREADABLE,
    error_code,
)
from umseitig.imports.sessions import enqueue_session_pairing
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import PhotoSide, SourceFile
from umseitig.storage.autocrop import enqueue_detect
from umseitig.storage.child import DecodeTimeout
from umseitig.storage.detect import detect_media_type
from umseitig.storage.formats import PageInfo, UnreadableFile, inspect_file
from umseitig.storage.originals import (
    FileTooLarge,
    StoredOriginal,
    UnsupportedFile,
    sha256_file,
    store_original,
)

log = logging.getLogger(__name__)

ERROR_DIR = "_error"


def move_to_error(import_dir: Path, source: Path, reason: str) -> Path:
    if not source.exists():
        raise FileNotFoundError(source)
    error_dir = import_dir / ERROR_DIR
    error_dir.mkdir(exist_ok=True)
    n = 0
    while True:
        name = source.name if n == 0 else f"{source.stem}-{n}{source.suffix}"
        n += 1
        target = error_dir / name
        note = error_dir / f"{name}.txt"
        if target.exists():
            continue
        try:
            # "x" claims the name, so nothing in _error/ is ever overwritten
            with note.open("x") as file:
                file.write(f"{reason}\n")
        except FileExistsError:
            continue
        shutil.move(source, target)
        return target


def _read(settings: Settings, path: Path) -> tuple[StoredOriginal, list[PageInfo], os.stat_result]:
    try:
        with path.open("rb") as file:
            head = file.read(16)
    except PermissionError as error:
        raise UnreadableFile(READ_ERROR) from error
    if detect_media_type(head) == "image/heic":
        raise UnreadableFile("HEIC is not supported yet")
    stored = store_original(settings.data_dir, path, max_bytes=settings.max_file_mb * 1024 * 1024)
    try:
        pages = inspect_file(
            settings.data_dir / stored.relpath,
            stored.media_type,
            max_pixels=settings.max_megapixels * 1_000_000,
            timeout=settings.decode_timeout_seconds,
        )
    except DecodeTimeout as error:
        raise UnreadableFile(TIMED_OUT) from error
    except RuntimeError as error:  # the decoder child crashed
        raise UnreadableFile(UNREADABLE) from error
    if not pages:
        raise UnreadableFile(NO_PAGES)
    return stored, pages, path.stat()


def _enqueue_pairing(db: Session, row: SourceFile) -> None:
    if row.session_id:
        enqueue_session_pairing(db, row.session_id)
        return
    enqueue(
        db,
        "pairing.update",
        {"source_file_id": str(row.id)},
        priority=Priority.IMPORT,
        dedupe_key=f"pairing:file:{row.id}",
    )


def mark_removed(db: Session, source_file_id: UUID) -> None:
    """Records that the source is gone, so a file that shows up later is a new one."""
    db.execute(
        update(SourceFile)
        .where(SourceFile.id == source_file_id)
        .values(source_removed_at=datetime.now(UTC))
    )
    db.commit()


def _look_again(row: SourceFile, stat: os.stat_result) -> None:
    """A file that changed since the watcher looked is still being written: wait for it."""
    row.state = "seen"
    row.source_size = stat.st_size
    row.source_mtime = stat.st_mtime
    row.stable_passes = 0
    row.last_change_at = datetime.now(UTC)


def _changed(row: SourceFile, path: Path) -> os.stat_result | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    same = (stat.st_size, stat.st_mtime) == (row.source_size, row.source_mtime)
    return None if same else stat


def _fail(
    engine: Engine,
    settings: Settings,
    source_file_id: UUID,
    path: Path,
    reason: str,
    *,
    delete_source: bool,
    enqueue_pairing: bool,
) -> None:
    # committed before the file moves, so a crash in between still leaves the reason on record
    with Session(engine) as db, db.begin():
        row = db.get_one(SourceFile, source_file_id)
        if row.channel == "folder" and row.state == "ready" and (stat := _changed(row, path)):
            _look_again(row, stat)  # a file that is still being written is not damaged
            return
        row.state = "failed"
        row.error = reason
        row.error_code = error_code(reason)
        channel = row.channel
        if enqueue_pairing and row.session_id:
            _enqueue_pairing(db, row)
    if not delete_source:
        return
    if path.exists():
        if channel != "folder":
            path.unlink(missing_ok=True)
        else:
            try:
                move_to_error(settings.import_dir, path, reason)
            except OSError:
                log.exception("could not move %s to %s", path, ERROR_DIR)
                return
    with Session(engine) as db:
        mark_removed(db, source_file_id)


def import_path(
    engine: Engine,
    settings: Settings,
    source_file_id: UUID,
    path: Path,
    *,
    delete_source: bool,
    enqueue_pairing: bool = True,
) -> None:
    try:
        stored, pages, stat = _read(settings, path)
    except FileNotFoundError:
        if path.exists():
            raise
        reason = GONE_BEFORE_IMPORT
    except UnreadableFile as error:
        reason = str(error)
    except FileTooLarge:
        reason = TOO_LARGE
    except UnsupportedFile:
        reason = NOT_SUPPORTED
    else:
        # one transaction: the row, its sides and the follow-up jobs, so a crash after the
        # commit cannot lose them; the source is deleted only after it
        with Session(engine) as db, db.begin():
            row = db.get_one(SourceFile, source_file_id)
            if row.state != "ready":
                return  # the watcher gave up on it meanwhile, or a sweep failed an abandoned upload
            if row.channel == "folder" and not (
                stat.st_size == stored.size == row.source_size and stat.st_mtime == row.source_mtime
            ):
                # still being written: the stored copy may be short, so look again later
                _look_again(row, stat)
                return
            row.state = "imported"
            row.error = row.error_code = None
            row.sha256 = stored.sha256
            row.stored_relpath = stored.relpath
            row.media_type = stored.media_type
            row.size_bytes = stored.size
            row.page_count = len(pages)
            sides = [
                PhotoSide(
                    source_file_id=row.id,
                    page_index=index,
                    kind="pending",
                    width=page.width,
                    height=page.height,
                    dpi=page.dpi,
                    is_blank=page.is_blank,
                    looks_like_photo=page.looks_like_photo,
                )
                for index, page in enumerate(pages)
            ]
            db.add_all(sides)
            db.flush()
            for side in sides:
                # runs first (higher priority) so the first previews already use the crop
                enqueue_detect(db, side, row)
                enqueue(
                    db,
                    "previews.render",
                    {
                        "relpath": stored.relpath,
                        "side_id": str(side.id),
                        "edit_version": 0,
                        "media_type": stored.media_type,
                        "page_index": side.page_index,
                    },
                    # behind the crop detection above, which a render after a rotation may precede
                    priority=Priority.IMPORT + 1,
                    dedupe_key=f"preview:{side.id}:0",
                )
            if enqueue_pairing:
                _enqueue_pairing(db, row)
        if delete_source and _unlink_if_same(path, stored.sha256):
            with Session(engine) as db:
                mark_removed(db, source_file_id)
        return
    _fail(
        engine,
        settings,
        source_file_id,
        path,
        reason,
        delete_source=delete_source,
        enqueue_pairing=enqueue_pairing,
    )


def _unlink_if_same(path: Path, sha256: str) -> bool:
    """Deletes the source only if it is byte for byte the file that was stored.

    Returns whether the source is gone afterwards.
    """
    try:
        if sha256_file(path) == sha256:
            path.unlink(missing_ok=True)
        else:
            log.warning("%s changed after it was stored, keeping it", path)
            return False
    except FileNotFoundError:
        pass
    return True


def _unchanged(row: SourceFile) -> Path | None:
    """The source path if it still holds the file this row was made from."""
    if row.source_path is None:
        return None
    path = Path(row.source_path)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    if stat.st_size == row.source_size and stat.st_mtime == row.source_mtime:
        return path
    return None


def run_import_job(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    with Session(engine) as db:
        row = db.get(SourceFile, UUID(payload["source_file_id"]))
        if row is None:
            return
        db.expunge(row)
    if row.state == "ready":
        if row.source_path is None:
            raise ValueError(f"source file {row.id} has no path")
        import_path(engine, settings, row.id, Path(row.source_path), delete_source=True)
    elif (
        row.state in ("imported", "failed")
        and row.source_removed_at is None
        and (path := _unchanged(row))
    ):
        # a crash between the commit and the delete or move: finish it, never import again
        if row.state == "imported":
            if _unlink_if_same(path, row.sha256 or ""):
                with Session(engine) as db:
                    mark_removed(db, row.id)
        else:
            move_to_error(settings.import_dir, path, row.error or "import failed")
            with Session(engine) as db:
                mark_removed(db, row.id)


@register("import.file")
def import_file_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        run_import_job(engine, settings, payload)
    finally:
        engine.dispose()
