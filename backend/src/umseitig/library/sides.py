import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.jobs.queue import Priority, enqueue
from umseitig.library.history import log_change
from umseitig.models import Album, Photo, PhotoSide, SourceFile, User
from umseitig.storage.previews import existing_versions, preview_relpaths, raw_relpath

router = APIRouter(prefix="/api/v1/sides")

Editor = Annotated[User, Depends(require_role(Role.editor))]
Viewer = Annotated[User, Depends(require_role(Role.viewer))]
IMMUTABLE = "private, max-age=31536000, immutable"
REVALIDATE = "private, no-cache"
MIN_CROP_AREA = 0.01
FILE_SUFFIX = {"400": "400.webp", "2048": "2048.webp"}


def validate_quad(corners: list[list[float]]) -> list[list[float]]:
    """Four normalized corners: top-left, top-right, bottom-right, bottom-left."""
    if len(corners) != 4 or any(len(c) != 2 for c in corners):
        raise ValueError("a crop is four [x, y] corners")
    if any(not 0 <= v <= 1 for c in corners for v in c):
        raise ValueError("crop coordinates must lie between 0 and 1")
    points = [(c[0], c[1]) for c in corners]
    turns = [
        (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        for a, b, c in zip(points, points[1:] + points[:1], points[2:] + points[:2], strict=True)
    ]
    if any(t <= 0 for t in turns):
        raise ValueError("the crop corners must form a convex quadrilateral in clockwise order")
    area = (
        abs(
            sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(points, points[1:] + points[:1], strict=True)
            )
        )
        / 2
    )
    if area <= MIN_CROP_AREA:
        raise ValueError("the crop must cover more than 1 % of the image")
    return corners


class SideEditIn(BaseModel):
    rotation: Literal[0, 90, 180, 270] = 0
    crop: list[list[float]] | None = None
    version: int

    @field_validator("crop")
    @classmethod
    def _quad(cls, value: list[list[float]] | None) -> list[list[float]] | None:
        return None if value is None else validate_quad(value)

    @model_validator(mode="after")
    def _something_to_change(self) -> SideEditIn:
        if not self.model_fields_set & {"rotation", "crop"}:
            raise ValueError("send rotation, crop or both")
        return self


class SideEditOut(BaseModel):
    id: uuid.UUID
    kind: str
    photo_id: uuid.UUID
    rotation: int
    crop: list[list[float]] | None
    crop_origin: str
    edit_version: int
    photo_version: int


@router.patch("/{side_id}")
def edit_side(side_id: uuid.UUID, body: SideEditIn, user: Editor, db: DbSession) -> SideEditOut:
    side = db.get(PhotoSide, side_id)
    if side is None or side.photo_id is None or side.kind not in ("front", "back"):
        raise HTTPException(status_code=404, detail="not_found")
    photo_id = side.photo_id
    # a write first, so SQLite takes its lock before the version is read
    db.execute(
        update(Photo)
        .where(Photo.id == photo_id)
        .values(version=Photo.version)
        .execution_options(synchronize_session=False)
    )
    photo = db.scalars(
        select(Photo)
        .where(Photo.id == photo_id, Photo.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    ).first()
    side = db.scalars(
        select(PhotoSide)
        .where(PhotoSide.id == side_id, PhotoSide.photo_id == photo_id)
        .execution_options(populate_existing=True)
    ).first()
    if photo is None or side is None or side.kind not in ("front", "back"):
        raise HTTPException(status_code=404, detail="not_found")
    if photo.version != body.version:
        raise HTTPException(status_code=409, detail="version_conflict")
    changes: dict[str, Any] = {}
    if "rotation" in body.model_fields_set and body.rotation != side.rotation:
        changes["rotation"] = body.rotation
    if "crop" in body.model_fields_set and body.crop != side.crop:
        changes["crop"] = body.crop
    if changes:
        for attribute, new in changes.items():
            log_change(
                db, photo.id, f"{side.kind}.{attribute}", getattr(side, attribute), new, user.id
            )
            setattr(side, attribute, new)
        if "crop" in changes:
            side.crop_origin = "manual"
        photo.version += 1
        side.edit_version += 1
        file = db.get_one(SourceFile, side.source_file_id)
        enqueue(
            db,
            "previews.render",
            {
                "relpath": file.stored_relpath,
                "side_id": str(side.id),
                "edit_version": side.edit_version,
                "media_type": file.media_type,
                "page_index": side.page_index,
                "rotation": side.rotation,
                "crop": side.crop,
            },
            priority=Priority.PREVIEW,
            dedupe_key=f"preview:{side.id}:{side.edit_version}",
        )
    return SideEditOut(
        id=side.id,
        kind=side.kind,
        photo_id=photo.id,
        rotation=side.rotation,
        crop=side.crop,
        crop_origin=side.crop_origin,
        edit_version=side.edit_version,
        photo_version=photo.version,
    )


def may_view(db: Session, user: User, side: PhotoSide) -> bool:
    if side.discarded_at is not None:
        return False
    if Role(user.role) != Role.viewer:
        return True
    if side.photo_id is not None and side.kind in ("front", "back"):
        shown = db.scalar(
            select(Photo.id).where(
                Photo.id == side.photo_id, Photo.visible.is_(True), Photo.deleted_at.is_(None)
            )
        )
        if shown is not None:
            return True
    return (
        db.scalar(
            select(Album.id).where(
                or_(Album.envelope_side_id == side.id, Album.cover_side_id == side.id)
            )
        )
        is not None
    )


def _visible_side(db: Session, user: User, side_id: uuid.UUID) -> PhotoSide:
    side = db.get(PhotoSide, side_id)
    if side is None or not may_view(db, user, side):
        raise HTTPException(status_code=404, detail="not_found")
    return side


@router.get("/{side_id}/preview/{size}")
def side_preview(
    side_id: uuid.UUID,
    size: Literal["400", "2048"],
    user: Viewer,
    db: DbSession,
    request: Request,
    v: Annotated[int | None, Query(ge=0)] = None,
) -> FileResponse:
    side = _visible_side(db, user, side_id)
    data_dir: Path = request.app.state.settings.data_dir
    wanted = side.edit_version if v is None else v
    path = data_dir / preview_relpaths(side.id, wanted)[size]
    exact = path.is_file()
    if not exact:
        # the render of this version is still queued: show the newest one that exists
        versions = existing_versions(data_dir, side.id)
        files = [p for n in sorted(versions, reverse=True) for p in versions[n]]
        newest = next((p for p in files if p.name.endswith(FILE_SUFFIX[size])), None)
        if newest is None:
            raise HTTPException(status_code=404, detail="preview_pending")
        path = newest
    # the URL names the version only when the client sent v, so only then is the file immutable
    cache = IMMUTABLE if exact and v is not None else REVALIDATE
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": cache})


@router.get("/{side_id}/raw")
def side_raw(side_id: uuid.UUID, user: Editor, db: DbSession, request: Request) -> FileResponse:
    side = _visible_side(db, user, side_id)
    path = request.app.state.settings.data_dir / raw_relpath(side.id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="preview_pending")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": IMMUTABLE})
