import base64
import binascii
import json
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import Select, and_, exists, or_, select
from sqlalchemy.orm import Session, aliased

from umseitig.ai.origin import record_person_write
from umseitig.analysis.quality import RESCAN_BELOW
from umseitig.db import lock_rows
from umseitig.imports.schemas import AlbumRef, OwnerRef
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
    Neighbours,
    PhotoItem,
    PhotoOut,
    PhotoPage,
    PhotoPatch,
    PhotoSideOut,
    PlaceIn,
    QualityOut,
    TagRef,
)
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    ExportItem,
    FieldOrigin,
    Photo,
    PhotoSide,
    PhotoTag,
    Suggestion,
    User,
)
from umseitig.models import now as utcnow
from umseitig.places.backfill import probe_once, queue_completion
from umseitig.storage.previews import rerender

PAGE = 120
REJECTED = ("invalid_date", "future", "unrecognised", "part_of_day_needs_day")
NO_DATE = {"value": None, "precision": None, "approximate": False, "text": None}


class Refusal(Exception):
    """An error response whose body is not the usual `{"detail": code}`."""

    def __init__(
        self, status: int, body: dict[str, Any], headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(body["detail"])
        self.status = status
        self.body = body
        self.headers = headers


def refusal_response(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, Refusal)  # noqa: S101
    return JSONResponse(status_code=error.status, content=error.body, headers=error.headers)


def refuse(
    status: int, code: str, *, headers: dict[str, str] | None = None, **extra: Any
) -> Refusal:
    return Refusal(status, {"detail": code, **extra}, headers)


def _ids(ids: Iterable[uuid.UUID]) -> list[str]:
    return sorted(str(i) for i in ids)


# --- reading ---------------------------------------------------------------------------------


def _side_out(side: PhotoSide | None) -> PhotoSideOut | None:
    return PhotoSideOut.model_validate(side, from_attributes=True) if side else None


def _quality(front: PhotoSide | None) -> QualityOut | None:
    if front is None or front.quality_total is None:
        return None
    return QualityOut(
        sharpness=front.quality_sharpness or 0,
        exposure=front.quality_exposure or 0,
        resolution=front.quality_resolution or 0,
        total=front.quality_total,
    )


def _build(
    photo: Photo,
    sides: dict[str, PhotoSide],
    albums: Iterable[Any],
    origins: dict[str, str],
    quality: bool,
) -> PhotoOut:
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
        origin_album_id=photo.origin_album_id,
        front=_side_out(sides.get("front")),
        back=_side_out(sides.get("back")),
        albums=[AlbumRef(id=i, name=n) for i, n in albums],
        tags=[TagRef(id=t.id, name=t.name) for t in sorted(photo.tags, key=lambda t: t.name_key)],
        deleted_at=photo.deleted_at,
        quality=_quality(sides.get("front")) if quality else None,
        origins=origins,
    )


def photo_outs(db: Session, photos: Sequence[Photo], *, quality: bool = False) -> list[PhotoOut]:
    """Several photos in three queries, tags apart; `quality` is for editors."""
    ids = [p.id for p in photos]
    sides: dict[uuid.UUID, dict[str, PhotoSide]] = {i: {} for i in ids}
    for side in db.scalars(
        select(PhotoSide)
        .where(PhotoSide.photo_id.in_(ids), PhotoSide.kind.in_(("front", "back")))
        .execution_options(populate_existing=True)
    ):
        if side.photo_id is not None:
            sides[side.photo_id][side.kind] = side
    albums: dict[uuid.UUID, list[Any]] = {i: [] for i in ids}
    rows = db.execute(
        select(AlbumPhoto.photo_id, Album.id, Album.name)
        .join(Album, AlbumPhoto.album_id == Album.id)
        .where(AlbumPhoto.photo_id.in_(ids))
        .order_by(Album.name, Album.id)
    )
    for photo_id, album_id, name in rows:
        albums[photo_id].append((album_id, name))
    origins: dict[uuid.UUID, dict[str, str]] = {i: {} for i in ids}
    for photo_id, field, origin in db.execute(
        select(FieldOrigin.photo_id, FieldOrigin.field, FieldOrigin.origin).where(
            FieldOrigin.photo_id.in_(ids)
        )
    ):
        origins[photo_id][field] = origin
    return [_build(p, sides[p.id], albums[p.id], origins[p.id], quality) for p in photos]


def photo_out(db: Session, photo: Photo, *, quality: bool = False) -> PhotoOut:
    """`quality` is for editors; the viewer's detail leaves it out."""
    return photo_outs(db, [photo], quality=quality)[0]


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


def _listing(
    *,
    album_id: uuid.UUID | None,
    tag_id: uuid.UUID | None,
    undated: bool,
    crop_check: bool,
    rescan: bool,
    open_suggestions: bool,
    auto_dates: bool,
    exported: bool | None = None,
) -> Select[Photo, uuid.UUID, int, bool, bool]:
    front, back = aliased(PhotoSide), aliased(PhotoSide)
    auto_date = exists().where(
        FieldOrigin.photo_id == Photo.id, FieldOrigin.field == "date", FieldOrigin.origin == "auto"
    )
    query = (
        select(Photo, front.id, front.edit_version, back.id.is_not(None), auto_date)
        .join(front, and_(front.photo_id == Photo.id, front.kind == "front"))
        .outerjoin(back, and_(back.photo_id == Photo.id, back.kind == "back"))
        .where(Photo.visible.is_(True), Photo.deleted_at.is_(None))
        .order_by(Photo.date_value.is_(None), Photo.date_value, Photo.scanned_at, Photo.id)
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
        query = query.where(or_(front.crop_origin == "unsure", back.crop_origin == "unsure"))
    if exported is not None:
        sent = exists().where(
            ExportItem.photo_id == Photo.id, ExportItem.state.in_(("done", "already_there"))
        )
        query = query.where(sent if exported else ~sent)
    if rescan:  # a front that was never analysed has no quality and is not listed
        query = query.where(front.quality_total < RESCAN_BELOW)
    if open_suggestions:
        query = query.where(
            exists().where(Suggestion.photo_id == Photo.id, Suggestion.state == "open")
        )
    if auto_dates:
        query = query.where(auto_date)
    return query


def _before(photo: Photo) -> Any:
    earlier = or_(
        Photo.scanned_at < photo.scanned_at,
        and_(Photo.scanned_at == photo.scanned_at, Photo.id < photo.id),
    )
    if photo.date_value is None:
        return or_(Photo.date_value.is_not(None), earlier)
    return or_(
        Photo.date_value < photo.date_value,
        and_(Photo.date_value == photo.date_value, earlier),
    )


def photo_neighbours(db: Session, photo: Photo, **filters: Any) -> Neighbours:
    """The photos right before and after `photo` in the grid with these filters."""
    query = _listing(**filters).with_only_columns(Photo.id).order_by(None)
    order = (Photo.date_value.is_(None), Photo.date_value, Photo.scanned_at, Photo.id)
    return Neighbours(
        prev=db.scalar(query.where(_before(photo)).order_by(*(o.desc() for o in order)).limit(1)),
        next=db.scalar(query.where(_after(_encode(photo))).order_by(*order).limit(1)),
    )


def photo_page(db: Session, *, cursor: str | None, limit: int, **filters: Any) -> PhotoPage:
    query = _listing(**filters).limit(limit + 1)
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
            auto_date=auto,
        )
        for p, side_id, edit_version, has_back, auto in page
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


def lock_albums(db: Session, required: Iterable[uuid.UUID], also: Iterable[uuid.UUID] = ()) -> None:
    """Albums come before photos in the lock order; `also` may be gone, `required` may not."""
    wanted = set(required)
    found = {a.id for a in lock_rows(db, Album, wanted | set(also))}
    if wanted - found:
        raise refuse(422, "album_not_found", album_ids=_ids(wanted - found))


def usable(photo: Photo | None) -> bool:
    return photo is not None and photo.visible and photo.deleted_at is None


def lock_photos(db: Session, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Photo]:
    return {p.id: p for p in lock_rows(db, Photo, ids)}


def write_field(
    db: Session,
    photo: Photo,
    field: str,
    value: Any,
    user_id: uuid.UUID | None,
    batch: uuid.UUID | None,
    origin: str = "manual",
) -> bool:
    old = field_value(photo, field)
    apply_field_value(photo, field, value)
    new = field_value(photo, field)
    log_change(db, photo.id, field, old, new, user_id, batch)
    if old == new:
        return False
    if field == "place":
        queue_completion(db, photo, photo.version + 1)  # every caller bumps it after
    # an undo lands here too: the restored value has no known origin, so it counts as typed
    record_person_write(db, photo.id, field, new, user_id, origin)
    return True


def context_album(db: Session, photo: Photo) -> Album | None:
    """The album whose period a date is read in: the origin album while the photo is in it, else
    the only album it is in."""
    album_id = photo.origin_album_id
    if album_id is not None and not db.scalar(
        select(AlbumPhoto.album_id).where(
            AlbumPhoto.album_id == album_id, AlbumPhoto.photo_id == photo.id
        )
    ):
        album_id = None
    if album_id is None:
        only = db.scalars(
            select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo.id).limit(2)
        )
        found = list(only)
        album_id = found[0] if len(found) == 1 else None
    return db.get(Album, album_id) if album_id else None


def date_field(db: Session, photo: Photo, text: str | None) -> dict[str, Any]:
    if text is None:
        return NO_DATE
    album = context_album(db, photo)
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
        value = date_field(db, photo, edits["date_text"])
        changed |= write_field(db, photo, "date", value, user.id, batch)
    if "rotation_delta" in edits:
        front = side_of(photo, "front")
        if front is not None:
            turned = (front.rotation + edits["rotation_delta"]) % 360
            if write_field(db, photo, "front.rotation", turned, user.id, batch):
                rerender(db, front, turned=True)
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
        current = photo_out(db, photo, quality=True).model_dump(mode="json")
        raise refuse(409, "version_conflict", current=current)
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
    return photo_out(db, photo, quality=True)


def bulk_edit(db: Session, user: User, body: BulkIn, batch: uuid.UUID | None = None) -> BulkResult:
    # shortcut: several queries per photo in bulk (1,000 photos take 2 to 6 s on SQLite, which is
    # write-locked meanwhile), preload memberships and tags if that gets too slow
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
    batch = batch or uuid.uuid4()
    with probe_once(db):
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
                rerender(db, side, crop_changed=attribute == "crop", turned=attribute == "rotation")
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
        lock_rows(db, Album, wanted)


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
    return photo_out(db, photos[photo_id], quality=True)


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
