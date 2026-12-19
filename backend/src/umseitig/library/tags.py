import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import and_, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.models import Photo, PhotoTag, Tag, User

router = APIRouter(prefix="/api/v1/tags")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Editor = Annotated[User, Depends(require_role(Role.editor))]
TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TagIn(BaseModel):
    name: TagName


class TagOut(BaseModel):
    id: uuid.UUID
    name: str
    photo_count: int


def _tags(db: Session, tag_id: uuid.UUID | None = None) -> list[TagOut]:
    query = (
        select(Tag, func.count(Photo.id))
        .outerjoin(PhotoTag, PhotoTag.tag_id == Tag.id)
        .outerjoin(
            Photo,
            and_(
                Photo.id == PhotoTag.photo_id, Photo.visible.is_(True), Photo.deleted_at.is_(None)
            ),
        )
        .group_by(Tag.id)
        .order_by(Tag.name_key)
    )
    if tag_id is not None:
        query = query.where(Tag.id == tag_id)
    return [TagOut(id=t.id, name=t.name, photo_count=n) for t, n in db.execute(query)]


def _flush(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="tag_exists") from None


def _get(db: Session, tag_id: uuid.UUID) -> Tag:
    tag = db.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="not_found")
    return tag


@router.get("")
def list_tags(_: Viewer, db: DbSession) -> list[TagOut]:
    return _tags(db)


@router.post("", status_code=201)
def create_tag(body: TagIn, _: Editor, db: DbSession) -> TagOut:
    tag = Tag(name=body.name, name_key=body.name.casefold())
    db.add(tag)
    _flush(db)
    return _tags(db, tag.id)[0]


@router.patch("/{tag_id}")
def rename_tag(tag_id: uuid.UUID, body: TagIn, _: Editor, db: DbSession) -> TagOut:
    tag = _get(db, tag_id)
    tag.name, tag.name_key = body.name, body.name.casefold()
    _flush(db)
    return _tags(db, tag.id)[0]


@router.delete("/{tag_id}", status_code=204)
def delete_tag(tag_id: uuid.UUID, _: Editor, db: DbSession) -> None:
    tag = _get(db, tag_id)
    db.execute(delete(PhotoTag).where(PhotoTag.tag_id == tag.id))
    db.delete(tag)
