import shutil
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from umseitig.config import Settings, get_settings
from umseitig.db import make_engine
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import PhotoSide, SourceFile
from umseitig.storage.detect import detect_media_type
from umseitig.storage.formats import PageInfo, UnreadableFile, inspect_file
from umseitig.storage.originals import (
    FileTooLarge,
    StoredOriginal,
    UnsupportedFile,
    store_original,
)

ERROR_DIR = "_error"


def move_to_error(import_dir: Path, source: Path, reason: str) -> Path:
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


def _read(settings: Settings, path: Path) -> tuple[StoredOriginal, list[PageInfo]]:
    with path.open("rb") as file:
        if detect_media_type(file.read(16)) == "image/heic":
            raise UnreadableFile("HEIC is not supported yet")
    stored = store_original(settings.data_dir, path, max_bytes=settings.max_file_mb * 1024 * 1024)
    try:
        pages = inspect_file(
            settings.data_dir / stored.relpath,
            stored.media_type,
            max_pixels=settings.max_megapixels * 1_000_000,
        )
    except RuntimeError as error:  # the decoder child crashed
        raise UnreadableFile("damaged or unreadable file") from error
    return stored, pages


def _enqueue_pairing(db: Session, row: SourceFile) -> None:
    key = f"session:{row.session_id}" if row.session_id else f"file:{row.id}"
    payload = (
        {"session_id": str(row.session_id)} if row.session_id else {"source_file_id": str(row.id)}
    )
    enqueue(db, "pairing.update", payload, priority=Priority.IMPORT, dedupe_key=f"pairing:{key}")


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
        row.state = "failed"
        row.error = reason
        channel = row.channel
        if enqueue_pairing and row.session_id:
            _enqueue_pairing(db, row)
    if delete_source:
        if channel == "folder":
            move_to_error(settings.import_dir, path, reason)
        else:
            path.unlink(missing_ok=True)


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
        stored, pages = _read(settings, path)
    except UnreadableFile as error:
        reason = str(error)
    except FileTooLarge:
        reason = "file is larger than the size limit"
    except UnsupportedFile:
        reason = "file type not supported"
    else:
        # one transaction: the row, its sides and the follow-up jobs, so a crash after the
        # commit cannot lose them; the source is deleted only after it
        with Session(engine) as db, db.begin():
            row = db.get_one(SourceFile, source_file_id)
            row.state = "imported"
            row.error = None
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
                    priority=Priority.PREVIEW,
                    dedupe_key=f"preview:{side.id}:0",
                )
            if enqueue_pairing:
                _enqueue_pairing(db, row)
        if delete_source:
            path.unlink(missing_ok=True)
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
    elif row.state in ("imported", "failed") and (path := _unchanged(row)):
        # a crash between the commit and the delete or move: finish it, never import again
        if row.state == "imported":
            path.unlink(missing_ok=True)
        else:
            move_to_error(settings.import_dir, path, row.error or "import failed")


@register("import.file")
def import_file_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        run_import_job(engine, settings, payload)
    finally:
        engine.dispose()
