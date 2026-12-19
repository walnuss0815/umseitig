import base64
import binascii
import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.orm import Session, aliased

from umseitig.imports.schemas import AlbumRef, OwnerRef
from umseitig.jobs.queue import Priority, enqueue
from umseitig.library.dates import parse_date
from umseitig.library.history import (
    TEXT_FIELDS,
    apply_field_value,
    field_value,
    log_change,
    side_of,
    tag_key,
)
from umseitig.library.routes import album_period
from umseitig.library.schemas import (
    BulkIn,
    BulkItem,
    BulkResult,
    HistoryOut,
    PhotoItem,
    PhotoOut,
    PhotoPage,
    PhotoPatch,
    PhotoSideOut,
    PlaceIn,
    TagRef,
)
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    User,
)
from umseitig.models import now as utcnow

PAGE = 120
REJECTED = ("invalid_date", "future", "unrecognised")
NO_DATE = {"value": None, "precision": None, "approximate": False, "text": None}


class Refusal(Exception):
    """An error response whose body is not the usual `{"detail": code}`."""

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        super().__init__(body["detail"])
        self.status = status
        self.body = body


def refusal_response(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, Refusal)  # noqa: S101
    return JSONResponse(status_code=error.status, content=error.body)


def refuse(status: int, code: str, **extra: Any) -> Refusal:
    return Refusal(status, {"detail": code, **extra})


def _ids(ids: Iterable[uuid.UUID]) -> list[str]:
    return sorted(str(i) for i in ids)


# --- reading ---------------------------------------------------------------------------------


def _side_out(side: PhotoSide | None) -> PhotoSideOut | None:
    return PhotoSideOut.model_validate(side, from_attributes=True) if side else None


def photo_out(db: Session, photo: Photo) -> PhotoOut:
    sides = {
        s.kind: s
        for s in db.scalars(
            select(PhotoSide)
            .where(PhotoSide.photo_id == photo.id)
            .execution_options(populate_existing=True)
        )
    }
    albums = db.execute(
        select(Album.id, Album.name)
        .join(AlbumPhoto, AlbumPhoto.album_id == Album.id)
        .where(AlbumPhoto.photo_id == photo.id)
        .order_by(Album.name, Album.id)
    )
    return PhotoOut(
        id=photo.id,
        version=photo.version,
        own_description=photo.own_description,
        back_text=photo.back_text,
        back_names=photo.back_names,
        caption=photo.caption,
        date_value=photo.date_value,
        date_precision=photo.date_precision,
        date_approximate=photo.date_approximate,
        date_text=photo.date_text,
        place_name=photo.place_name,
        latitude=photo.latitude,
        longitude=photo.longitude,
        front=_side_out(sides.get("front")),
        back=_side_out(sides.get("back")),
        albums=[AlbumRef(id=i, name=n) for i, n in albums],
        tags=[TagRef(id=t.id, name=t.name) for t in sorted(photo.tags, key=lambda t: t.name_key)],
        deleted_at=photo.deleted_at,
    )


def _encode(photo: Photo) -> str:
    date = photo.date_value
    key = [date is None, date.isoformat() if date else None, photo.scanned_at.isoformat()]
    return base64.urlsafe_b64encode(json.dumps([*key, str(photo.id)]).encode()).decode()


def _after(cursor: str) -> Any:
    try:
        key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        if not (
            isinstance(key, list)
            and len(key) == 4
            and isinstance(key[0], bool)
            and isinstance(key[1], str | None)
            and isinstance(key[2], str)
            and isinstance(key[3], str)
        ):
            raise ValueError("unexpected cursor")
        undated, date, scanned, last = key
        scanned_at, last_id = datetime.fromisoformat(scanned), uuid.UUID(last)
        last_date = datetime.fromisoformat(date) if date else None
    except binascii.Error, ValueError, TypeError:
        raise refuse(422, "invalid_cursor") from None
    later = or_(
        Photo.scanned_at > scanned_at,
        and_(Photo.scanned_at == scanned_at, Photo.id > last_id),
    )
    if undated or last_date is None:
        return and_(Photo.date_value.is_(None), later)
    return or_(
        Photo.date_value.is_(None),
        Photo.date_value > last_date,
        and_(Photo.date_value == last_date, later),
    )


def photo_page(
    db: Session,
    *,
    album_id: uuid.UUID | None,
    tag_id: uuid.UUID | None,
    undated: bool,
    crop_check: bool,
    cursor: str | None,
    limit: int,
) -> PhotoPage:
    front, back = aliased(PhotoSide), aliased(PhotoSide)
    query = (
        select(Photo, front.id, front.edit_version, back.id.is_not(None))
        .join(front, and_(front.photo_id == Photo.id, front.kind == "front"))
        .outerjoin(back, and_(back.photo_id == Photo.id, back.kind == "back"))
        .where(Photo.visible.is_(True), Photo.deleted_at.is_(None))
        .order_by(Photo.date_value.is_(None), Photo.date_value, Photo.scanned_at, Photo.id)
        .limit(limit + 1)
    )
    if album_id:
        query = query.where(
            exists().where(AlbumPhoto.photo_id == Photo.id, AlbumPhoto.album_id == album_id)
        )
    if tag_id:
        query = query.where(
            exists().where(PhotoTag.photo_id == Photo.id, PhotoTag.tag_id == tag_id)
        )
    if undated:
        query = query.where(Photo.date_value.is_(None))
    if crop_check:
        query = query.where(front.crop_origin == "unsure")
    if cursor:
        query = query.where(_after(cursor))
    rows = db.execute(query).all()
    page = rows[:limit]
    items = [
        PhotoItem(
            id=p.id,
            version=p.version,
            date_value=p.date_value,
            date_precision=p.date_precision,
            date_approximate=p.date_approximate,
            date_text=p.date_text,
            front_side_id=side_id,
            front_edit_version=edit_version,
            has_back=has_back,
        )
        for p, side_id, edit_version, has_back in page
    ]
    more = len(rows) > limit
    return PhotoPage(items=items, next_cursor=_encode(page[-1][0]) if more else None)


def front_of(photo: Photo) -> PhotoSide:
    front = side_of(photo, "front")
    if front is None:
        raise refuse(404, "not_found")
    return front


def get_photo(db: Session, photo_id: uuid.UUID, *, editor: bool) -> Photo:
    photo = db.get(Photo, photo_id)
    if photo is None or (not editor and (not photo.visible or photo.deleted_at is not None)):
        raise refuse(404, "not_found")
    return photo


def history(db: Session, photo_id: uuid.UUID) -> list[HistoryOut]:
    get_photo(db, photo_id, editor=True)
    rows = db.execute(
        select(ChangeLog, User.id, User.display_name)
        .outerjoin(User, User.id == ChangeLog.changed_by)
        .where(ChangeLog.photo_id == photo_id)
        .order_by(ChangeLog.changed_at.desc(), ChangeLog.id.desc())
    )
    return [
        HistoryOut(
            id=c.id,
            field=c.field,
            old_value=c.old_value,
            new_value=c.new_value,
            changed_at=c.changed_at,
            batch_id=c.batch_id,
            changed_by=OwnerRef(id=user_id, display_name=name) if user_id else None,
        )
        for c, user_id, name in rows
    ]


# --- writing ---------------------------------------------------------------------------------


def _lock(db: Session, model: Any, ids: Iterable[uuid.UUID]) -> dict[Any, Any]:
    """Rows locked in ascending id order, read after the lock so they are current."""
    wanted = sorted(set(ids))
    if db.get_bind().dialect.name == "sqlite":  # only a write takes SQLite's lock
        db.execute(
            update(model)
            .where(model.id.in_(wanted))
            .values(version=model.version, updated_at=model.updated_at)
            .execution_options(synchronize_session=False)
        )
    rows = db.scalars(
        select(model)
        .where(model.id.in_(wanted))
        .order_by(model.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return {row.id: row for row in rows}


def lock_albums(db: Session, required: Iterable[uuid.UUID], also: Iterable[uuid.UUID] = ()) -> None:
    """Albums come before photos in the lock order; `also` may be gone, `required` may not."""
    wanted = set(required)
    found = set(_lock(db, Album, wanted | set(also)))
    if wanted - found:
        raise refuse(422, "album_not_found", album_ids=_ids(wanted - found))


def usable(photo: Photo | None) -> bool:
    return photo is not None and photo.visible and photo.deleted_at is None


def lock_photos(db: Session, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Photo]:
    return _lock(db, Photo, ids)


def write_field(
    db: Session, photo: Photo, field: str, value: Any, user_id: uuid.UUID, batch: uuid.UUID | None
) -> bool:
    old = field_value(photo, field)
    apply_field_value(photo, field, value)
    new = field_value(photo, field)
    log_change(db, photo.id, field, old, new, user_id, batch)
    return bool(old != new)


def rerender(db: Session, side: PhotoSide) -> None:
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


def _date_value(db: Session, photo: Photo, text: str | None) -> dict[str, Any]:
    if text is None:
        return NO_DATE
    album_id = photo.origin_album_id
    if album_id is None:
        only = db.scalars(
            select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo.id).limit(2)
        )
        found = list(only)
        album_id = found[0] if len(found) == 1 else None
    album = db.get(Album, album_id) if album_id else None
    parsed = parse_date(
        text, today=datetime.now(UTC).date(), period=album_period(album) if album else None
    )
    if parsed.error in REJECTED:
        raise refuse(422, parsed.error)
    if parsed.value is None:  # no_year: the text is kept, there is no date yet
        return {**NO_DATE, "text": text}
    return {
        "value": parsed.value.isoformat(),
        "precision": parsed.precision,
        "approximate": parsed.approximate,
        "text": text,
    }


def edit_photo(
    db: Session, user: User, photo: Photo, edits: dict[str, Any], batch: uuid.UUID | None
) -> bool:
    """Writes the edits (field name to new value), logs them and bumps the version once."""
    changed = False
    for field in (*TEXT_FIELDS, "place", "tags", "albums"):
        if field in edits:
            changed |= write_field(db, photo, field, edits[field], user.id, batch)
    if "date_text" in edits:  # after the albums: they are the date's context
        value = _date_value(db, photo, edits["date_text"])
        changed |= write_field(db, photo, "date", value, user.id, batch)
    if "rotation_delta" in edits:
        front = side_of(photo, "front")
        if front is not None:
            turned = (front.rotation + edits["rotation_delta"]) % 360
            if write_field(db, photo, "front.rotation", turned, user.id, batch):
                rerender(db, front)
                changed = True
    if edits.get("trash"):
        photo.deleted_at, photo.deleted_by = utcnow(), user.id
        changed = True
    if changed:
        photo.version += 1
    return changed


def _open(db: Session, photo_id: uuid.UUID, version: int) -> Photo:
    photo = lock_photos(db, [photo_id]).get(photo_id)
    if photo is None or not usable(photo):
        raise refuse(404, "not_found")
    if photo.version != version:
        raise refuse(409, "version_conflict", current=photo_out(db, photo).model_dump(mode="json"))
    return photo


def patch_photo(db: Session, user: User, photo_id: uuid.UUID, body: PhotoPatch) -> PhotoOut:
    sent = body.model_fields_set - {"version"}
    edits: dict[str, Any] = {f: getattr(body, f) for f in sent if f in (*TEXT_FIELDS, "date_text")}
    if "place" in sent:
        edits["place"] = (body.place or PlaceIn()).value()
    if "tags" in sent:
        edits["tags"] = body.tags
    if "albums" in sent:
        # unlocked read is safe: a join or leave bumps the photo version, so a stale one ends in 409
        current = db.scalars(select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo_id))
        lock_albums(db, body.albums, current)  # leaving an album may clear its cover
        edits["albums"] = body.albums
    photo = _open(db, photo_id, body.version)
    edit_photo(db, user, photo, edits, None)
    return photo_out(db, photo)


def bulk_edit(db: Session, user: User, body: BulkIn) -> BulkResult:
    # shortcut: several queries per photo in bulk, preload memberships and tags if 1000-item bulks
    # get slow
    ops = body.set
    sent = ops.model_fields_set
    touched_albums = {a for a in (ops.add_album, ops.remove_album) if a}
    lock_albums(db, [a for a in [ops.add_album] if a], [a for a in [ops.remove_album] if a])
    photos = lock_photos(db, [i.photo_id for i in body.items])
    stale = [
        i.photo_id
        for i in body.items
        if (p := photos.get(i.photo_id)) is None or not usable(p) or p.version != i.version
    ]
    if stale:
        raise refuse(409, "version_conflict", photo_ids=_ids(stale))
    batch = uuid.uuid4()
    for item in sorted(body.items, key=lambda i: i.photo_id):
        photo = photos[item.photo_id]
        edits: dict[str, Any] = {}
        if "date_text" in sent:
            edits["date_text"] = ops.date_text
        if "place" in sent:
            edits["place"] = (ops.place or PlaceIn()).value()
        if ops.add_tags or ops.remove_tags:
            drop = {tag_key(n) for n in ops.remove_tags or []}
            keep = [t.name for t in photo.tags if t.name_key not in drop]
            edits["tags"] = [*keep, *(ops.add_tags or [])]
        if touched_albums:
            current = {uuid.UUID(a) for a in field_value(photo, "albums")}
            edits["albums"] = (current | ({ops.add_album} if ops.add_album else set())) - (
                {ops.remove_album} if ops.remove_album else set()
            )
        if ops.rotation_delta:
            edits["rotation_delta"] = ops.rotation_delta
        if ops.trash:
            edits["trash"] = True
        edit_photo(db, user, photo, edits, batch)
    db.flush()
    return BulkResult(
        batch_id=batch,
        items=[
            BulkItem(photo_id=i.photo_id, version=photos[i.photo_id].version) for i in body.items
        ],
    )


# --- undo ------------------------------------------------------------------------------------


def _undo(
    db: Session,
    user: User,
    photos: dict[uuid.UUID, Photo],
    changes: list[ChangeLog],
    batch: uuid.UUID | None,
) -> None:
    """Restores the old values, all or nothing: every field must still hold what the change set."""
    failed: set[uuid.UUID] = set()
    undone: set[uuid.UUID] = set()
    for change in sorted(changes, key=lambda c: (c.changed_at, c.id), reverse=True):
        photo = photos.get(change.photo_id)
        if photo is None or not usable(photo):
            failed.add(change.photo_id)
            continue
        try:
            if field_value(photo, change.field) != change.new_value:
                raise LookupError("changed since")
            write_field(db, photo, change.field, change.old_value, user.id, batch)
        except LookupError:  # a side or album that is gone
            failed.add(change.photo_id)
            continue
        undone.add(photo.id)
        kind, _, attribute = change.field.partition(".")
        if attribute:
            side = side_of(photo, kind)
            if side is not None:
                if attribute == "crop":
                    side.crop_origin = "manual"
                rerender(db, side)
    if failed:
        raise refuse(409, "changed_since", photo_ids=_ids(failed))
    for photo_id in undone:
        photos[photo_id].version += 1


def _lock_albums_of(db: Session, changes: list[ChangeLog]) -> None:
    """Restoring albums touches the album rows, which come before the photos in the lock order."""
    wanted = {
        uuid.UUID(album)
        for c in changes
        if c.field == "albums"
        for album in [*(c.old_value or []), *(c.new_value or [])]
    }
    if wanted:
        _lock(db, Album, wanted)


def undo_change(db: Session, user: User, photo_id: uuid.UUID, change_id: uuid.UUID) -> PhotoOut:
    change = db.get(ChangeLog, change_id)
    if change is None or change.photo_id != photo_id:
        raise refuse(404, "not_found")
    _lock_albums_of(db, [change])
    photos = lock_photos(db, [photo_id])
    # read again under the lock, like the batch
    change = db.scalars(
        select(ChangeLog)
        .where(ChangeLog.id == change_id, ChangeLog.photo_id == photo_id)
        .execution_options(populate_existing=True)
    ).first()
    if change is None or not usable(photos.get(photo_id)):
        raise refuse(404, "not_found")
    try:
        _undo(db, user, photos, [change], None)
    except Refusal as error:
        raise refuse(error.status, error.body["detail"]) from None  # one photo: no id list
    return photo_out(db, photos[photo_id])


def undo_batch(db: Session, user: User, batch_id: uuid.UUID) -> BulkResult:
    changes = list(db.scalars(select(ChangeLog).where(ChangeLog.batch_id == batch_id)))
    if not changes:
        raise refuse(404, "not_found")
    _lock_albums_of(db, changes)
    photos = lock_photos(db, {c.photo_id for c in changes})
    # the changes are read again under the lock, so none is missed
    changes = list(
        db.scalars(
            select(ChangeLog)
            .where(ChangeLog.batch_id == batch_id)
            .execution_options(populate_existing=True)
        )
    )
    batch = uuid.uuid4()
    _undo(db, user, photos, changes, batch)
    return BulkResult(
        batch_id=batch,
        items=[BulkItem(photo_id=i, version=photos[i].version) for i in sorted(photos)],
    )
