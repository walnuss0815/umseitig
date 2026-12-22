import logging
import threading
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.export import settings as export_settings
from umseitig.export.build import build_planned, file_name, plan_export
from umseitig.export.errors import ExportError
from umseitig.export.preview import ExportPreviewOut, export_preview
from umseitig.export.template import (
    render_description,
    unknown_placeholders,
)
from umseitig.library import photos
from umseitig.library.schemas import Strict
from umseitig.models import Photo, User
from umseitig.streaming import ClosingResponse

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Editor = Annotated[User, Depends(require_role(Role.editor))]
Admin = Annotated[User, Depends(require_role(Role.admin))]

BUILDS = threading.BoundedSemaphore(2)
BUSY_AFTER_SECONDS = 1
RETRY_LATER = {"render_timeout"}
SOURCE_PROBLEMS = {"source_missing", "render_failed"}  # the photo's file, not the server


class TemplatePreviewIn(Strict):
    template: str = Field(max_length=2000)
    photo_id: uuid.UUID | None = None


class TemplatePreviewOut(BaseModel):
    description: str


def _refusal(photo_id: uuid.UUID, error: ExportError) -> HTTPException | photos.Refusal:
    log.warning("export %s failed: %s", photo_id, error)
    if error.code in RETRY_LATER:
        return HTTPException(503, error.code, headers={"Retry-After": "5"})
    return photos.refuse(409 if error.code in SOURCE_PROBLEMS else 500, error.code)


@router.get("/photos/{photo_id}/export")
def export_photo(
    photo_id: uuid.UUID, _: Viewer, db: DbSession, request: Request
) -> ClosingResponse:
    settings = request.app.state.settings
    photo = photos.get_photo(db, photo_id, editor=False)
    name = file_name(photo)
    try:
        plan = plan_export(
            db,
            settings,
            photo,
            language=export_settings.get_content_language(db),
            template=export_settings.get_template(db),
        )
    except ExportError as error:
        raise _refusal(photo_id, error) from error
    db.close()  # a build can take a while and must not hold a connection, nor wait with one
    if not BUILDS.acquire(timeout=BUSY_AFTER_SECONDS):
        raise HTTPException(503, "export_busy", headers={"Retry-After": "5"})
    try:
        built = build_planned(settings, plan)
    except ExportError as error:
        raise _refusal(photo_id, error) from error
    finally:
        BUILDS.release()
    file = built.path.open("rb")
    built.path.unlink()  # the open file stays readable; nothing is left behind if the client leaves
    headers = {
        "Content-Disposition": f'attachment; filename="{name}"',
        "Content-Length": str(built.size),
        "Cache-Control": "private, no-store",
    }
    return ClosingResponse(file, media_type="image/jpeg", headers=headers)


@router.get("/photos/{photo_id}/export-preview")
def preview_export(
    photo_id: uuid.UUID, _: Editor, db: DbSession, request: Request
) -> ExportPreviewOut:
    photo = photos.get_photo(db, photo_id, editor=False)
    try:
        return export_preview(db, request.app.state.settings, photo)
    except ExportError as error:
        raise _refusal(photo_id, error) from error


@router.post("/export/template/preview")
def preview_template(body: TemplatePreviewIn, _: Admin, db: DbSession) -> TemplatePreviewOut:
    if body.photo_id:
        photo = photos.get_photo(db, body.photo_id, editor=False)
    else:
        latest = db.scalar(
            select(Photo)
            .where(Photo.visible.is_(True), Photo.deleted_at.is_(None))
            .order_by(Photo.updated_at.desc(), Photo.id.desc())
            .limit(1)
        )
        if latest is None:
            raise photos.refuse(404, "not_found")
        photo = latest
    if unknown := unknown_placeholders(body.template):
        raise photos.refuse(422, "unknown_placeholder", placeholders=unknown)
    language = export_settings.get_content_language(db)
    return TemplatePreviewOut(description=render_description(photo, body.template, language))
