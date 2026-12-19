import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.ai.origin import set_origin
from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession, lock_rows
from umseitig.library.history import log_change
from umseitig.models import Album, Job, Photo, PhotoSide, User
from umseitig.storage.previews import (
    candidates,
    enqueue_render,
    preview_relpaths,
    raw_relpath,
    read_file,
    render_dedupe_key,
    rerender,
)

router = APIRouter(prefix="/api/v1/sides")

Editor = Annotated[User, Depends(require_role(Role.editor))]
Viewer = Annotated[User, Depends(require_role(Role.viewer))]
IMMUTABLE = "private, max-age=31536000, immutable"
REVALIDATE = "private, no-cache"
MIN_CROP_AREA = 0.01


def validate_quad(corners: list[list[float]]) -> list[list[float]]:
    """Four normalized corners in clockwise order, kept as sent."""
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
    crop: list[list[float]] | None = Field(
        None,
        description=(
            "Four [x, y] corners in 0..1 of the upright image, in clockwise order. The first is"
            " the top-left of the cropped result, then top-right, bottom-right, bottom-left;"
            " it need not be the top-left of the photo (a skewed or turned photo starts"
            " elsewhere). null clears the crop. Sending the crop of a side whose crop is unsure,"
            " changed or not, marks it as checked."
        ),
    )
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
    photo = next(iter(lock_rows(db, Photo, [photo_id])), None)
    side = db.scalars(
        select(PhotoSide)
        .where(PhotoSide.id == side_id, PhotoSide.photo_id == photo_id)
        .execution_options(populate_existing=True)
    ).first()
    if (
        photo is None
        or photo.deleted_at is not None
        or side is None
        or side.kind not in ("front", "back")
    ):
        raise HTTPException(status_code=404, detail="not_found")
    if photo.version != body.version:
        raise HTTPException(status_code=409, detail="version_conflict")
    changes: dict[str, Any] = {}
    if "rotation" in body.model_fields_set and body.rotation != side.rotation:
        changes["rotation"] = body.rotation
    if "crop" in body.model_fields_set and body.crop != side.crop:
        changes["crop"] = body.crop
    # sending the crop of an unsure side, even unchanged, says it is fine as it is
    confirmed = "crop" in body.model_fields_set and side.crop_origin == "unsure"
    if changes or confirmed:
        for attribute, new in changes.items():
            log_change(
                db, photo.id, f"{side.kind}.{attribute}", getattr(side, attribute), new, user.id
            )
            setattr(side, attribute, new)
            set_origin(db, photo.id, f"{side.kind}.{attribute}", "manual", user.id)
        photo.version += 1
        if changes:
            rerender(db, side, crop_changed="crop" in changes, turned="crop" not in changes)
        if confirmed:
            side.crop_origin = "manual"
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
    if Role(user.role) != Role.viewer:
        return True  # also discarded sides: the trash lists them
    if side.discarded_at is not None:
        return False
    if side.photo_id is not None:
        # a cover that is a photo's front shows only while that photo does
        return (
            side.kind in ("front", "back")
            and db.scalar(
                select(Photo.id).where(
                    Photo.id == side.photo_id, Photo.visible.is_(True), Photo.deleted_at.is_(None)
                )
            )
            is not None
        )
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


def _respond(request: Request, found: tuple[bytes, str], cache: str) -> Response:
    content, etag = found
    headers = {"Cache-Control": cache, "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content, media_type="image/webp", headers=headers)


@router.get("/{side_id}/preview/{size}")
def side_preview(
    side_id: uuid.UUID,
    size: Literal["400", "2048"],
    user: Viewer,
    db: DbSession,
    request: Request,
    v: Annotated[int | None, Query(ge=0)] = None,
) -> Response:
    side = _visible_side(db, user, side_id)
    data_dir: Path = request.app.state.settings.data_dir
    wanted = side.edit_version if v is None else v
    exact = data_dir / preview_relpaths(side.id, wanted)[size]
    for path in candidates(data_dir, side.id, size, wanted):
        if found := read_file(path):
            # the URL names the version only when the client sent v, so only then is it immutable
            return _respond(
                request, found, IMMUTABLE if path == exact and v is not None else REVALIDATE
            )
    raise HTTPException(status_code=404, detail="preview_pending")


@router.get("/{side_id}/raw")
def side_raw(side_id: uuid.UUID, user: Editor, db: DbSession, request: Request) -> Response:
    side = _visible_side(db, user, side_id)
    found = read_file(request.app.state.settings.data_dir / raw_relpath(side.id))
    if found is None:
        # a side from before raw copies existed: a render writes one. A failed render is not
        # retried on every reload; a done one that left no raw file (rendered before raw copies
        # existed) is queued again
        latest = db.scalar(
            select(Job)
            .where(Job.dedupe_key == render_dedupe_key(side))
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(1)
        )
        if latest is not None and latest.state == "failed":
            raise HTTPException(status_code=404, detail="preview_failed")
        if latest is None or latest.state == "done":
            try:
                with db.begin_nested():
                    stored = enqueue_render(db, side)
            except IntegrityError:
                pass  # another request queued it first
            else:
                if not stored:
                    raise HTTPException(status_code=404, detail="preview_failed")
            db.commit()  # the 404 below would roll the job back
        raise HTTPException(status_code=404, detail="preview_pending")
    return _respond(request, found, IMMUTABLE)
