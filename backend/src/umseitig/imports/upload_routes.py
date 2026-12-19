import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal, NoReturn

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select, update

from umseitig.auth.deps import Role, require_role
from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.imports.folders import INTERNAL
from umseitig.imports.importer import _fail, import_path
from umseitig.imports.schemas import AlbumName, PairingMode, SessionOut, SideOut
from umseitig.imports.sessions import (
    _lock_session,
    _settle,
    _side_out,
    session_out,
    update_session,
)
from umseitig.models import (
    Album,
    ImportLoad,
    ImportSession,
    Photo,
    PhotoSide,
    SourceFile,
    User,
)
from umseitig.storage.previews import preview_relpaths

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")

Editor = Annotated[User, Depends(require_role(Role.editor))]
Viewer = Annotated[User, Depends(require_role(Role.viewer))]
CHUNK = 1 << 20
CACHE_FOREVER = "private, max-age=31536000, immutable"


class BackOut(BaseModel):
    photo_id: uuid.UUID
    version: int
    back: SideOut


def _stream(upload: UploadFile, settings: Settings) -> Path:
    """Copies the upload to data/tmp, up to one byte past the limit for the importer to reject."""
    tmp_dir = settings.data_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_dir / str(uuid.uuid7())
    left = settings.max_file_mb * 1024 * 1024 + 1
    with path.open("wb") as out:
        while left > 0 and (chunk := upload.file.read(min(CHUNK, left))):
            out.write(chunk)
            left -= len(chunk)
    return path


def _name(upload: UploadFile) -> str:
    return (upload.filename or "upload")[:255]  # display only, never part of a path


def _new_file(
    user: User, upload: UploadFile, session_id: uuid.UUID | None, now: datetime
) -> SourceFile:
    return SourceFile(
        session_id=session_id,
        imported_by=user.id,
        channel="upload",
        original_name=_name(upload),
        state="ready",
        first_seen_at=now,
        last_change_at=now,
    )


def _import(request: Request, row_id: uuid.UUID, path: Path) -> None:
    """Imports one upload; whatever goes wrong fails that row, so the session can still settle.

    The route deletes the temp file itself.
    """
    engine, settings = request.app.state.engine, request.app.state.settings
    try:
        import_path(engine, settings, row_id, path, delete_source=False, enqueue_pairing=False)
    except Exception:
        log.exception("importing upload %s failed", row_id)
        _fail(engine, settings, row_id, path, INTERNAL, delete_source=False, enqueue_pairing=False)


@router.post("/uploads", status_code=201)
def upload_files(
    files: Annotated[list[UploadFile], File(alias="files[]")],
    pairing_mode: Annotated[PairingMode, Form()],
    user: Editor,
    db: DbSession,
    request: Request,
    album_id: Annotated[uuid.UUID | None, Form()] = None,
    album_name: Annotated[AlbumName | None, Form()] = None,
) -> SessionOut:
    settings: Settings = request.app.state.settings
    if album_id is not None and album_name is not None:
        raise HTTPException(status_code=422, detail="give at most one of album_name and album_id")
    if album_id is not None and db.get(Album, album_id) is None:
        raise HTTPException(status_code=404, detail="album_not_found")
    paths: list[Path] = []
    try:
        # the copying comes first: nothing is written meanwhile, so no write lock is held
        for upload in files:
            paths.append(_stream(upload, settings))
        if album_id is None and album_name is not None:
            album = Album(name=album_name)
            db.add(album)
            db.flush()
            album_id = album.id
        now = datetime.now(UTC)
        session = ImportSession(
            user_id=user.id,
            album_id=album_id,
            kind="upload",
            pairing_mode=pairing_mode,
            expects_envelope=False,
            state="stopping",
            stopped_at=now,
        )
        db.add(session)
        db.flush()
        rows = [_new_file(user, upload, session.id, now) for upload in files]
        db.add_all(rows)
        db.commit()  # the importer works on its own connection
        for row, path in zip(rows, paths, strict=True):
            _import(request, row.id, path)
    finally:
        for path in paths:
            path.unlink(missing_ok=True)
    db.commit()  # drop the rows loaded before the import, it changed them
    update_session(
        db, session.id, datetime.now(UTC), timedelta(seconds=settings.load_pause_seconds)
    )
    return session_out(db, session, settings.data_dir)


def _reject(
    db: DbSession,
    sides: list[PhotoSide],
    user: User,
    status: int,
    detail: str,
    settle: uuid.UUID | None = None,
) -> NoReturn:
    if settle is not None:
        _lock_session(db, settle)
    now = datetime.now(UTC)
    for side in sides:
        side.discarded_at, side.discarded_by = now, user.id
    if settle is not None:
        # a pairing that ran meanwhile may have warned about the side that is gone now
        db.flush()
        _settle(db, db.get_one(ImportSession, settle))
    db.commit()
    raise HTTPException(status_code=status, detail=detail)


@router.post("/photos/{photo_id}/back")
def add_back(
    photo_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    user: Editor,
    db: DbSession,
    request: Request,
    version: Annotated[int | None, Form()] = None,
) -> BackOut:
    settings: Settings = request.app.state.settings
    conflict = HTTPException(status_code=409, detail="version_conflict")
    photo = db.get(Photo, photo_id)
    if photo is None or photo.deleted_at is not None:
        raise HTTPException(status_code=404, detail="not_found")
    if version is not None and version != photo.version:
        raise conflict
    placed = db.execute(
        select(
            PhotoSide.kind,
            SourceFile.session_id,
            SourceFile.load_number,
            SourceFile.first_seen_at,
            ImportLoad.closed_at,
        )
        .join(SourceFile, SourceFile.id == PhotoSide.source_file_id)
        .outerjoin(
            ImportLoad,
            (ImportLoad.session_id == SourceFile.session_id)
            & (ImportLoad.number == SourceFile.load_number),
        )
        .where(PhotoSide.photo_id == photo_id)
    ).all()
    # the session rebuilds a load while it is open and would trip over a side it does not own
    if any(p.session_id is not None and p.closed_at is None for p in placed):
        raise HTTPException(status_code=409, detail="load_open")
    front = next((p for p in placed if p.kind == "front"), None)
    path = _stream(file, settings)
    try:
        # in the front's session and load, so the session view shows the back on its pair
        row = _new_file(
            user,
            file,
            front.session_id if front else None,
            front.first_seen_at if front else datetime.now(UTC),
        )
        row.load_number = front.load_number if front else None
        row.added_back = True
        db.add(row)
        db.commit()  # the importer works on its own connection
        _import(request, row.id, path)
    finally:
        path.unlink(missing_ok=True)
    db.refresh(row)  # the importer changed it on another connection
    if row.state == "failed":
        code = row.error_code or "unreadable"
        # a storage failure is the server's, the rest is about the file
        raise HTTPException(status_code=500 if code == "internal_error" else 422, detail=code)
    sides = list(db.scalars(select(PhotoSide).where(PhotoSide.source_file_id == row.id)))
    if len(sides) != 1:
        _reject(db, sides, user, 422, "one_page_only", row.session_id)
    side = sides[0]
    session = None
    if row.session_id is not None:
        # the lock of the import check, so a mode switch finishes before this attaches or after
        session = _lock_session(db, row.session_id)
    # compare and set, so a change made while the file was importing is not overwritten
    current = db.scalar(select(Photo.version).where(Photo.id == photo_id))
    expected = version if version is not None else current
    new_version = (
        None
        if expected is None
        else db.scalar(
            update(Photo)
            .where(Photo.id == photo_id, Photo.version == expected, Photo.deleted_at.is_(None))
            .values(version=expected + 1)
            .returning(Photo.version)
        )
    )
    if new_version is None:
        _reject(db, sides, user, 409, "version_conflict", row.session_id)
    for old in db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo_id, PhotoSide.kind == "back")
    ):
        old.photo_id = None
    db.flush()  # one back per photo: the old one must be free first
    side.kind, side.photo_id = "back", photo_id  # no position: it is no part of the scan order
    db.flush()
    if session is not None:
        _settle(db, session)  # the back may be the repair the load was waiting for
    return BackOut(
        photo_id=photo_id,
        version=new_version,
        back=_side_out(side, row.original_name, settings.data_dir),
    )


@router.get("/sides/{side_id}/preview/{size}")
def side_preview(
    side_id: uuid.UUID, size: Literal["400", "2048"], _: Viewer, db: DbSession, request: Request
) -> FileResponse:
    side = db.get(PhotoSide, side_id)
    if side is None or side.discarded_at is not None:
        raise HTTPException(status_code=404, detail="not_found")
    path = request.app.state.settings.data_dir / preview_relpaths(side.id, side.edit_version)[size]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="preview_pending")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": CACHE_FOREVER})
