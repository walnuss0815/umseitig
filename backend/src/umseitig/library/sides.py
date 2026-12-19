import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library.history import log_change
from umseitig.models import Album, Job, Photo, PhotoSide, User
from umseitig.storage.previews import (
    enqueue_render,
    existing_versions,
    preview_relpaths,
    raw_relpath,
    render_dedupe_key,
)

router = APIRouter(prefix="/api/v1/sides")

Editor = Annotated[User, Depends(require_role(Role.editor))]
Viewer = Annotated[User, Depends(require_role(Role.viewer))]
IMMUTABLE = "private, max-age=31536000, immutable"
REVALIDATE = "private, no-cache"
MIN_CROP_AREA = 0.01
FILE_SUFFIX = {"400": "400.webp", "2048": "2048.webp"}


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
            " elsewhere). null clears the crop."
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
        enqueue_render(db, side)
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


def _read(path: Path) -> tuple[bytes, str] | None:
    """The file's bytes and ETag, or None if it is gone: renders delete older versions."""
    try:
        with path.open("rb") as file:
            stat = os.fstat(file.fileno())
            return file.read(), f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    except FileNotFoundError:
        return None


def _candidates(data_dir: Path, side_id: uuid.UUID, size: str, wanted: int) -> Iterator[Path]:
    yield data_dir / preview_relpaths(side_id, wanted)[size]
    # the render of this version is still queued: then the newest one that exists
    versions = existing_versions(data_dir, side_id)
    for number in sorted(versions, reverse=True):
        yield from (p for p in versions[number] if p.name.endswith(FILE_SUFFIX[size]))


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
    for path in _candidates(data_dir, side.id, size, wanted):
        if found := _read(path):
            # the URL names the version only when the client sent v, so only then is it immutable
            return _respond(
                request, found, IMMUTABLE if path == exact and v is not None else REVALIDATE
            )
    raise HTTPException(status_code=404, detail="preview_pending")


@router.get("/{side_id}/raw")
def side_raw(side_id: uuid.UUID, user: Editor, db: DbSession, request: Request) -> Response:
    side = _visible_side(db, user, side_id)
    found = _read(request.app.state.settings.data_dir / raw_relpath(side.id))
    if found is None:
        # a side from before raw copies existed: a render writes one, but only one is ever
        # queued per edit version, so a failed render is not retried on every reload
        latest = db.scalar(
            select(Job)
            .where(Job.dedupe_key == render_dedupe_key(side))
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(1)
        )
        if latest is not None and latest.state == "failed":
            raise HTTPException(status_code=404, detail="preview_failed")
        if latest is None:
            try:
                with db.begin_nested():
                    enqueue_render(db, side)
            except IntegrityError:
                pass  # another request queued it first
            db.commit()  # the 404 below would roll the job back
        raise HTTPException(status_code=404, detail="preview_pending")
    return _respond(request, found, IMMUTABLE)
