import datetime as dt
import logging
import threading
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from pydantic import Field, ValidationError
from sqlalchemy import select

from umseitig.auth.deps import Role, require_role
from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.export import settings as export_settings
from umseitig.export.build import BuiltFile, ExportPlan, build_planned, plan_export
from umseitig.export.closing import ClosingResponse
from umseitig.export.errors import ExportError
from umseitig.export.names import DEFAULT_PATTERN, NameInput, album_for, assign_names
from umseitig.export.routes import BUILDS
from umseitig.library.photos import refuse
from umseitig.library.schemas import Strict
from umseitig.models import Album, AlbumPhoto, Photo, User

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")

Editor = Annotated[User, Depends(require_role(Role.editor))]

ZIPS = threading.BoundedSemaphore(1)
BUILD_WAIT_SECONDS = 60
CHUNK = 1 << 16
ERRORS = "errors.txt"


class ZipIn(Strict):
    photo_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=1000)]
    album_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Entry:
    photo_id: uuid.UUID
    path: str
    plan: ExportPlan


class _Sink:
    """A write-only target without `seek`, so that zipfile writes data descriptors."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []

    def write(self, data: bytes) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def drain(self) -> bytes:
        data = b"".join(self.parts)
        self.parts.clear()
        return data


def _build(settings: Settings, plan: ExportPlan) -> BuiltFile:
    if not BUILDS.acquire(timeout=BUILD_WAIT_SECONDS):
        raise ExportError("export_busy")
    try:
        return build_planned(settings, plan)
    finally:
        BUILDS.release()


def stream_zip(
    settings: Settings,
    entries: list[Entry],
    failed: list[tuple[uuid.UUID, str]],
    when: dt.datetime,
) -> Generator[bytes]:
    """The ZIP as chunks: one photo is built, written and deleted at a time.

    Photos that cannot be built are left out and listed (id and code) in `errors.txt`.
    """
    sink = _Sink()
    archive = zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED)  # type: ignore[call-overload]
    stamp = (when.year, when.month, when.day, when.hour, when.minute, when.second)
    failed = list(failed)

    def info(path: str, size: int) -> zipfile.ZipInfo:
        entry = zipfile.ZipInfo(path, stamp)
        entry.compress_type = zipfile.ZIP_STORED
        entry.external_attr = 0o644 << 16
        entry.file_size = size
        return entry

    for entry in entries:
        try:
            built = _build(settings, entry.plan)
        except ExportError as error:
            log.warning("zip: %s left out: %s", entry.photo_id, error)
            failed.append((entry.photo_id, error.code))
            continue
        except Exception:
            log.exception("zip: %s left out", entry.photo_id)
            failed.append((entry.photo_id, "internal_error"))
            continue
        try:
            with (
                built.path.open("rb") as source,
                archive.open(info(entry.path, built.size), "w") as out,
            ):
                while chunk := source.read(CHUNK):
                    out.write(chunk)
                    yield sink.drain()
            yield sink.drain()
        finally:
            built.path.unlink(missing_ok=True)
    if failed:
        text = "".join(f"{photo_id} {code}\n" for photo_id, code in failed).encode()
        archive.writestr(info(ERRORS, len(text)), text)
    archive.close()
    yield sink.drain()


def _release_after(stream: Iterator[bytes]) -> Generator[bytes]:
    try:
        yield b""  # the caller starts this, so that closing it always reaches `finally`
        yield from stream
    finally:
        ZIPS.release()


@router.post("/exports/zip")
def download_zip(
    payload: Annotated[str, Form()], _: Editor, db: DbSession, request: Request
) -> ClosingResponse:
    try:
        body = ZipIn.model_validate_json(payload)
    except ValidationError as error:
        raise refuse(422, "invalid_payload") from error
    ids = list(dict.fromkeys(body.photo_ids))
    shown = {
        p.id: p
        for p in db.scalars(
            select(Photo).where(
                Photo.id.in_(ids), Photo.visible.is_(True), Photo.deleted_at.is_(None)
            )
        )
    }
    if missing := [str(i) for i in ids if i not in shown]:
        raise refuse(422, "photo_not_found", photo_ids=sorted(missing))
    given = None
    if body.album_id:
        album = db.get(Album, body.album_id)
        if album is None:
            raise refuse(422, "album_not_found", album_ids=[str(body.album_id)])
        given = album.name
    members: dict[uuid.UUID, list[str]] = defaultdict(list)
    for photo_id, name in db.execute(
        select(AlbumPhoto.photo_id, Album.name)
        .join(Album, Album.id == AlbumPhoto.album_id)
        .where(AlbumPhoto.photo_id.in_(ids))
    ):
        members[photo_id].append(name)
    origins = {p.origin_album_id for p in shown.values()} - {None}
    origin_names: dict[uuid.UUID | None, str] = {
        album_id: name
        for album_id, name in db.execute(select(Album.id, Album.name).where(Album.id.in_(origins)))
    }
    language = export_settings.get_content_language(db)
    template = export_settings.get_template(db)
    settings: Settings = request.app.state.settings
    named = assign_names(
        [
            NameInput(
                p.id,
                album_for(
                    chosen=given,
                    origin=origin_names.get(p.origin_album_id),
                    albums=members[p.id],
                    language=language,
                ),
                p.date_value,
                p.scanned_at,
            )
            for p in shown.values()
        ],
        DEFAULT_PATTERN,
        reserved={ERRORS},
    )
    entries, failed = [], []
    for item in named:
        try:
            plan = plan_export(
                db, settings, shown[item.photo_id], language=language, template=template
            )
        except ExportError as error:
            log.warning("zip: %s left out: %s", item.photo_id, error)
            failed.append((item.photo_id, error.code))
        else:
            entries.append(Entry(item.photo_id, f"{item.folder}/{item.name}", plan))
    # building happens while streaming, after the function-scoped session is closed
    if not ZIPS.acquire(blocking=False):
        raise refuse(503, "export_busy", headers={"Retry-After": "5"})
    when = dt.datetime.now(dt.UTC)
    stream = _release_after(stream_zip(settings, entries, failed, when))
    next(stream)
    return ClosingResponse(
        stream,
        close=stream.close,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="umseitig-{when.date().isoformat()}.zip"',
            "Cache-Control": "private, no-store",
        },
    )
