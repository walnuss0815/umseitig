import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from umseitig.auth.deps import Role, at_least, require_role
from umseitig.db import DbSession
from umseitig.library import photos
from umseitig.library.schemas import (
    BulkIn,
    BulkResult,
    HistoryOut,
    Neighbours,
    PhotoOut,
    PhotoPage,
    PhotoPatch,
    UndoIn,
)
from umseitig.library.sides import REVALIDATE
from umseitig.models import User
from umseitig.storage.previews import candidates, open_file
from umseitig.streaming import ClosingResponse

router = APIRouter(prefix="/api/v1")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Editor = Annotated[User, Depends(require_role(Role.editor))]


@router.get("/photos")
def list_photos(
    user: Viewer,
    db: DbSession,
    album_id: uuid.UUID | None = None,
    tag_id: uuid.UUID | None = None,
    undated: bool = False,
    crop_check: bool = False,
    exported: bool | None = None,
    rescan: bool = False,
    open_suggestions: bool = False,
    auto_dates: bool = False,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = photos.PAGE,
) -> PhotoPage:
    return photos.photo_page(
        db,
        album_id=album_id,
        tag_id=tag_id,
        undated=undated,
        crop_check=crop_check,
        exported=exported,
        rescan=rescan and at_least(Role(user.role), Role.editor),  # the quality is for editors
        open_suggestions=open_suggestions,
        auto_dates=auto_dates,
        cursor=cursor,
        limit=limit,
    )


@router.get("/photos/{photo_id}/neighbours")
def photo_neighbours(
    photo_id: uuid.UUID,
    user: Viewer,
    db: DbSession,
    album_id: uuid.UUID | None = None,
    tag_id: uuid.UUID | None = None,
    undated: bool = False,
    crop_check: bool = False,
    exported: bool | None = None,
    rescan: bool = False,
    open_suggestions: bool = False,
    auto_dates: bool = False,
) -> Neighbours:
    editor = at_least(Role(user.role), Role.editor)
    return photos.photo_neighbours(
        db,
        photos.get_photo(db, photo_id, editor=editor),
        album_id=album_id,
        tag_id=tag_id,
        undated=undated,
        crop_check=crop_check,
        exported=exported,
        rescan=rescan and editor,  # the quality is for editors
        open_suggestions=open_suggestions,
        auto_dates=auto_dates,
    )


@router.post("/photos/bulk")
def bulk(body: BulkIn, user: Editor, db: DbSession) -> BulkResult:
    return photos.bulk_edit(db, user, body)


@router.get("/photos/{photo_id}")
def get_photo(photo_id: uuid.UUID, user: Viewer, db: DbSession) -> PhotoOut:
    editor = at_least(Role(user.role), Role.editor)
    return photos.photo_out(db, photos.get_photo(db, photo_id, editor=editor), quality=editor)


@router.patch("/photos/{photo_id}")
def patch_photo(photo_id: uuid.UUID, body: PhotoPatch, user: Editor, db: DbSession) -> PhotoOut:
    return photos.patch_photo(db, user, photo_id, body)


@router.get("/photos/{photo_id}/history")
def photo_history(photo_id: uuid.UUID, _: Editor, db: DbSession) -> list[HistoryOut]:
    return photos.history(db, photo_id)


@router.post("/photos/{photo_id}/undo")
def undo(photo_id: uuid.UUID, body: UndoIn, user: Editor, db: DbSession) -> PhotoOut:
    return photos.undo_change(db, user, photo_id, body.change_id)


@router.post("/changes/{batch_id}/undo")
def undo_batch(batch_id: uuid.UUID, user: Editor, db: DbSession) -> BulkResult:
    return photos.undo_batch(db, user, batch_id)


@router.get("/photos/{photo_id}/download")
def download(photo_id: uuid.UUID, user: Viewer, db: DbSession, request: Request) -> Response:
    photo = photos.get_photo(db, photo_id, editor=at_least(Role(user.role), Role.editor))
    front = photos.front_of(photo)
    data_dir = request.app.state.settings.data_dir
    for path in candidates(data_dir, front.id, "full", front.edit_version):
        if opened := open_file(path):
            file, etag, size = opened
            if request.headers.get("if-none-match") == etag:
                file.close()
                return Response(
                    status_code=304, headers={"ETag": etag, "Cache-Control": REVALIDATE}
                )
            day = photo.date_value
            stamp = f"{day.year:04d}-{day.month:02d}-{day.day:02d}" if day else "undated"
            headers = {
                "Content-Disposition": f'attachment; filename="{stamp}_{photo.id.hex[-8:]}.jpg"',
                "Content-Length": str(size),
                "Cache-Control": REVALIDATE,
                "ETag": etag,
            }
            return ClosingResponse(file, media_type="image/jpeg", headers=headers)
    raise photos.refuse(404, "preview_pending")
