import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library import duplicates, trash
from umseitig.library.schemas import KeptChange
from umseitig.models import Photo, PhotoSide, SourceFile, User
from umseitig.models import now as utcnow

router = APIRouter(prefix="/api/v1/trash")

Editor = Annotated[User, Depends(require_role(Role.editor))]
Admin = Annotated[User, Depends(require_role(Role.admin))]


class TrashPhoto(BaseModel):
    photo_id: uuid.UUID
    side_id: uuid.UUID
    edit_version: int
    deleted_at: datetime
    deleted_by: str | None
    days_left: int
    merged_into: uuid.UUID | None  # the keeper, when a merge put the photo here
    # photos in the trash whose back this photo holds from a merge: deleting it takes the back
    merged_back_pending: list[uuid.UUID]


class TrashSide(BaseModel):
    side_id: uuid.UUID
    edit_version: int
    discarded_at: datetime
    days_left: int
    session_id: uuid.UUID | None


class TrashOut(BaseModel):
    photos: list[TrashPhoto]
    sides: list[TrashSide]


class TrashIn(BaseModel):
    photo_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    side_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)


class TrashDone(BaseModel):
    photos: int
    sides: int
    kept_changes: list[KeptChange] = []  # the keepers of undone merges that were changed since


@router.get("")
def list_trash(_: Editor, db: DbSession) -> TrashOut:
    # shortcut: no pagination, add keyset paging if trash lists get into the thousands
    now = utcnow()
    photos = db.execute(
        select(Photo, PhotoSide, User.display_name)
        .join(PhotoSide, (PhotoSide.photo_id == Photo.id) & (PhotoSide.kind == "front"))
        .outerjoin(User, User.id == Photo.deleted_by)
        .where(Photo.deleted_at.is_not(None))
        .order_by(Photo.deleted_at.desc(), Photo.id)
    ).all()
    merges = duplicates.merged_into(db, [p for p, _, _ in photos])
    pending = duplicates.pending_backs(db, [p.id for p, _, _ in photos])
    sides = db.execute(
        select(PhotoSide, SourceFile.session_id)
        .join(SourceFile, SourceFile.id == PhotoSide.source_file_id)
        .where(PhotoSide.discarded_at.is_not(None))
        .order_by(PhotoSide.discarded_at.desc(), PhotoSide.id)
    )
    return TrashOut(
        photos=[
            TrashPhoto(
                photo_id=p.id,
                side_id=front.id,
                edit_version=front.edit_version,
                deleted_at=p.deleted_at,
                deleted_by=name,
                days_left=trash.days_left(p.deleted_at, now),
                merged_into=duplicates.keeper_of(merges[p.id]) if p.id in merges else None,
                merged_back_pending=pending.get(p.id, []),
            )
            for p, front, name in photos
            if p.deleted_at is not None
        ],
        sides=[
            TrashSide(
                side_id=s.id,
                edit_version=s.edit_version,
                discarded_at=s.discarded_at,
                days_left=trash.days_left(s.discarded_at, now),
                session_id=session_id,
            )
            for s, session_id in sides
            if s.discarded_at is not None
        ],
    )


def _refusal(problem: trash.Problem) -> JSONResponse:
    status, code, photo_ids, side_ids = problem
    content = {
        "detail": code,
        "photo_ids": [str(i) for i in photo_ids],
        "side_ids": [str(i) for i in side_ids],
    }
    return JSONResponse(status_code=status, content=content)


@router.post("/restore", response_model=TrashDone)
def restore(body: TrashIn, user: Editor, db: DbSession) -> TrashDone | JSONResponse:
    photo_ids, side_ids = sorted(set(body.photo_ids)), sorted(set(body.side_ids))
    problem, kept = trash.restore(db, user, photo_ids, side_ids)
    if problem:
        return _refusal(problem)
    return TrashDone(photos=len(photo_ids), sides=len(side_ids), kept_changes=kept)


@router.post("/delete", response_model=TrashDone)
def delete_for_good(
    body: TrashIn, _: Admin, db: DbSession, request: Request
) -> TrashDone | JSONResponse:
    photo_ids, side_ids = sorted(set(body.photo_ids)), sorted(set(body.side_ids))
    problem = trash.purge(
        db, request.app.state.settings.data_dir, utcnow(), photo_ids, side_ids, strict=True
    )
    if problem:
        return _refusal(problem)
    return TrashDone(photos=len(photo_ids), sides=len(side_ids))
