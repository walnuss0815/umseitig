import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession, lock_rows
from umseitig.library.history import log_change
from umseitig.library.schemas import TagName
from umseitig.models import Photo, PhotoTag, Tag, User

router = APIRouter(prefix="/api/v1/tags")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Editor = Annotated[User, Depends(require_role(Role.editor))]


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


def _lock_tag(db: Session, tag_id: uuid.UUID) -> Tag:
    """Locks the tag before anything else is read; the tag comes before photos.

    SQLite ignores row locks, so a no-op UPDATE takes its write lock. On PostgreSQL the lock does
    not touch the key, so a request attaching the tag (KEY SHARE, holding a photo lock) is not
    blocked and cannot end in a deadlock with this one, which wants those photos next.
    """
    if db.get_bind().dialect.name == "sqlite":
        db.execute(
            update(Tag)
            .where(Tag.id == tag_id)
            .values(name=Tag.name)
            .execution_options(synchronize_session=False)
        )
    tag = db.scalars(
        select(Tag)
        .where(Tag.id == tag_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).first()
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


def _retag(db: Session, user: User, tag: Tag, now: tuple[str, str] | None) -> None:
    """Logs `tags` and bumps every photo with the tag; `now` is its (name_key, name) afterwards."""
    photos: list[Photo] = []
    while True:  # a photo tagged while the others were locked is locked too, until none is new
        tagged = set(db.scalars(select(PhotoTag.photo_id).where(PhotoTag.tag_id == tag.id)))
        if tagged <= {p.id for p in photos}:
            break
        photos = lock_rows(db, Photo, tagged | {p.id for p in photos})
    names: dict[uuid.UUID, list[tuple[str, str]]] = {p.id: [] for p in photos}
    rows = db.execute(
        select(PhotoTag.photo_id, Tag.name_key, Tag.name)
        .join(Tag, Tag.id == PhotoTag.tag_id)
        .where(PhotoTag.photo_id.in_(list(names)))
    )
    for photo_id, name_key, name in rows:
        names[photo_id].append((name_key, name))
    batch = uuid.uuid7()
    for photo in photos:
        # the same list `field_value(photo, "tags")` gives: names in name_key order
        before = sorted(names[photo.id])
        after = [(k, n) for k, n in before if k != tag.name_key]
        after = sorted([*after, now]) if now else after
        if before != after:
            log_change(
                db, photo.id, "tags", [n for _, n in before], [n for _, n in after], user.id, batch
            )
            photo.version += 1


@router.patch("/{tag_id}")
def rename_tag(tag_id: uuid.UUID, body: TagIn, user: Editor, db: DbSession) -> TagOut:
    tag = _lock_tag(db, tag_id)
    key = body.name.casefold()
    _retag(db, user, tag, (key, body.name))
    tag.name, tag.name_key = body.name, key
    _flush(db)
    return _tags(db, tag.id)[0]


@router.delete("/{tag_id}", status_code=204)
def delete_tag(tag_id: uuid.UUID, user: Editor, db: DbSession) -> None:
    tag = _lock_tag(db, tag_id)
    _retag(db, user, tag, None)
    db.execute(delete(PhotoTag).where(PhotoTag.tag_id == tag.id))
    db.delete(tag)
    try:
        db.flush()
    except IntegrityError:  # a request attached the tag after its links were read here
        raise HTTPException(status_code=409, detail="tag_in_use_retry") from None
