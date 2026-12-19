import base64
import binascii
import json
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from umseitig.library.history import TEXT_FIELDS, field_value, side_of
from umseitig.library.photos import (
    _lock_albums_of,
    lock_albums,
    lock_photos,
    photo_out,
    refuse,
    usable,
    write_field,
)
from umseitig.library.schemas import (
    DuplicateOut,
    DuplicatePage,
    KeptChange,
    MergeIn,
    MergeOut,
)
from umseitig.models import AlbumPhoto, ChangeLog, DuplicatePair, Photo, PhotoSide, User
from umseitig.models import now as utcnow

PAGE = 50
FIELDS = (*TEXT_FIELDS, "date", "place")


def _cursor(pair: DuplicatePair) -> str:
    return base64.urlsafe_b64encode(
        json.dumps([str(pair.photo_a), str(pair.photo_b)]).encode()
    ).decode()


def _after(cursor: str) -> Any:
    try:
        key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        last_a, last_b = (uuid.UUID(k) for k in key)
    except binascii.Error, ValueError, TypeError:
        raise refuse(422, "invalid_cursor") from None
    return or_(
        DuplicatePair.photo_a > last_a,
        and_(DuplicatePair.photo_a == last_a, DuplicatePair.photo_b > last_b),
    )


def page(db: Session, *, cursor: str | None, limit: int) -> DuplicatePage:
    pa, pb = aliased(Photo), aliased(Photo)
    shown = and_(
        DuplicatePair.state == "open",
        pa.visible.is_(True),
        pa.deleted_at.is_(None),
        pb.visible.is_(True),
        pb.deleted_at.is_(None),
    )
    joined = [(pa, pa.id == DuplicatePair.photo_a), (pb, pb.id == DuplicatePair.photo_b)]
    query = (
        select(DuplicatePair, pa, pb)
        .join(*joined[0])
        .join(*joined[1])
        .where(shown)
        .order_by(DuplicatePair.photo_a, DuplicatePair.photo_b)
        .limit(limit + 1)
    )
    if cursor:
        query = query.where(_after(cursor))
    rows = db.execute(query).all()
    count = db.scalar(
        select(func.count())
        .select_from(DuplicatePair)
        .join(*joined[0])
        .join(*joined[1])
        .where(shown)
    )
    # shortcut: three queries per photo, batch them if a page of 50 gets slow
    items = [
        DuplicateOut(
            a=photo_out(db, a),
            b=photo_out(db, b),
            kind=pair.kind,
            distance=pair.distance,
            rotation=pair.rotation,
            suggested_keep=pair.suggested_keep,
        )
        for pair, a, b in rows[:limit]
    ]
    more = len(rows) > limit
    return DuplicatePage(
        items=items,
        next_cursor=_cursor(rows[limit - 1][0]) if more else None,
        open_count=count or 0,
    )


def not_duplicate(db: Session, a: uuid.UUID, b: uuid.UUID) -> None:
    pair = db.scalars(
        select(DuplicatePair)
        .where(DuplicatePair.photo_a == min(a, b), DuplicatePair.photo_b == max(a, b))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if pair is None:
        raise refuse(404, "not_found")
    if pair.state == "merged":
        raise refuse(409, "not_open")
    pair.state = "not_duplicate"


# --- merge -----------------------------------------------------------------------------------


def _empty(field: str, value: Any) -> bool:
    if field == "date":
        return value["value"] is None and value["text"] is None
    if field == "place":
        return value["name"] is None and value["latitude"] is None
    return not value


def _exchange(
    db: Session, mine: PhotoSide, theirs: PhotoSide, mine_owner: uuid.UUID, their_owner: uuid.UUID
) -> None:
    """Swaps two backs; one photo may have one back only, so one leaves the way first."""
    mine.photo_id = None
    db.flush()
    theirs.photo_id = mine_owner
    db.flush()
    mine.photo_id = their_owner
    db.flush()


def _albums_of(db: Session, photo_id: uuid.UUID) -> set[uuid.UUID]:
    return set(db.scalars(select(AlbumPhoto.album_id).where(AlbumPhoto.photo_id == photo_id)))


def merge(db: Session, user: User, a: uuid.UUID, b: uuid.UUID, body: MergeIn) -> MergeOut:
    if body.keep not in (a, b):
        raise refuse(422, "invalid_keep")
    keep_id, other_id = body.keep, (a if body.keep == b else b)
    key = (min(a, b), max(a, b))
    if db.get(DuplicatePair, key) is None:
        raise refuse(404, "not_found")
    # the album rows come first; read unlocked, safe as in patch: a join bumps the photo's version
    lock_albums(db, (), _albums_of(db, other_id) - _albums_of(db, keep_id))
    photos = lock_photos(db, key)
    if len(photos) != 2 or not all(usable(p) for p in photos.values()):
        raise refuse(404, "not_found")
    sent = {a: body.versions.a, b: body.versions.b}
    stale = sorted(str(i) for i in key if photos[i].version != sent[i])
    if stale:
        raise refuse(409, "version_conflict", photo_ids=stale)
    pair = db.scalars(
        select(DuplicatePair)
        .where(DuplicatePair.photo_a == key[0], DuplicatePair.photo_b == key[1])
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if pair is None:
        raise refuse(404, "not_found")
    if pair.state != "open":
        raise refuse(409, "not_open")
    keeper, other = photos[keep_id], photos[other_id]

    choices: dict[str, str] = {k: v for k, v in body.choices.items()}
    values = {f: (field_value(keeper, f), field_value(other, f)) for f in FIELDS}
    take: list[str] = []
    missing: list[str] = []
    for field, (mine, theirs) in values.items():
        if mine == theirs or _empty(field, theirs):
            continue
        if _empty(field, mine) or choices.get(field) == "other":
            take.append(field)
        elif field not in choices:
            missing.append(field)
    keeper_back, other_back = side_of(keeper, "back"), side_of(other, "back")
    if keeper_back and other_back and "back" not in choices:
        missing.append("back")
    if missing:
        raise refuse(422, "choice_required", fields=sorted(missing))

    batch = uuid.uuid4()
    logged = False
    for field in take:
        logged |= write_field(db, keeper, field, values[field][1], user.id, batch)
    tags = [t.name for t in keeper.tags] + [t.name for t in other.tags]
    logged |= write_field(db, keeper, "tags", tags, user.id, batch)
    albums = sorted(set(field_value(keeper, "albums")) | set(field_value(other, "albums")))
    logged |= write_field(db, keeper, "albums", albums, user.id, batch)

    moved = False
    pair.merged_back_side_id = pair.merged_displaced_back_side_id = None
    if other_back and not keeper_back:
        other_back.photo_id = keeper.id
        pair.merged_back_side_id = other_back.id
        moved = True
    elif keeper_back and other_back and choices["back"] == "other":
        _exchange(db, keeper_back, other_back, keeper.id, other.id)
        pair.merged_back_side_id, pair.merged_displaced_back_side_id = other_back.id, keeper_back.id
        moved = True

    stamp = utcnow()  # the trash and the pair share it: that ties the photo to this merge
    if logged or moved:
        keeper.version += 1
    other.deleted_at, other.deleted_by, other.version = stamp, user.id, other.version + 1
    pair.state, pair.merged_at = "merged", stamp
    pair.merged_batch_id = batch if logged else None
    db.flush()
    return MergeOut(photo=photo_out(db, keeper), trashed_id=other.id, batch_id=pair.merged_batch_id)


# --- undo ------------------------------------------------------------------------------------


def keeper_of(pair: DuplicatePair, loser_id: uuid.UUID) -> uuid.UUID:
    return pair.photo_b if pair.photo_a == loser_id else pair.photo_a


def merged_into(db: Session, photos: Sequence[Photo]) -> dict[uuid.UUID, DuplicatePair]:
    """The merge that put each of these trashed photos there: the pair merged at its trash time."""
    trashed = {p.id: p for p in photos if p.deleted_at is not None}
    if not trashed:
        return {}
    ids = list(trashed)
    rows = db.scalars(
        select(DuplicatePair)
        .where(
            DuplicatePair.state == "merged",
            or_(DuplicatePair.photo_a.in_(ids), DuplicatePair.photo_b.in_(ids)),
        )
        .execution_options(populate_existing=True)
    )
    found: dict[uuid.UUID, DuplicatePair] = {}
    for pair in rows:
        for photo_id in (pair.photo_a, pair.photo_b):
            photo = trashed.get(photo_id)
            if photo is not None and photo.deleted_at == pair.merged_at:
                found[photo_id] = pair
    return found


def lock_albums_for_undo(db: Session, pairs: Sequence[DuplicatePair]) -> None:
    """The undo may join or leave albums, whose rows come before the photos in the lock order."""
    batches = {p.merged_batch_id for p in pairs if p.merged_batch_id}
    if batches:
        _lock_albums_of(
            db, list(db.scalars(select(ChangeLog).where(ChangeLog.batch_id.in_(batches))))
        )


def _bring_backs_back(
    db: Session, pair: DuplicatePair, keeper: Photo, loser: Photo
) -> tuple[bool, bool]:
    """(something was due, it was put back); a back that is not where the merge left it stays."""
    if pair.merged_back_side_id is None:
        return False, False
    came = db.get(PhotoSide, pair.merged_back_side_id)
    if came is None or came.photo_id != keeper.id or came.kind != "back":
        return True, False
    if pair.merged_displaced_back_side_id is None:
        if side_of(loser, "back") is not None:
            return True, False
        came.photo_id = loser.id
        db.flush()
        return True, True
    went = db.get(PhotoSide, pair.merged_displaced_back_side_id)
    if went is None or went.photo_id != loser.id or went.kind != "back":
        return True, False
    _exchange(db, came, went, keeper.id, loser.id)
    return True, True


def undo_merge(db: Session, user: User, pair: DuplicatePair, loser: Photo) -> KeptChange | None:
    """Puts the keeper back as it was before the merge as far as it still is as the merge left it.

    What the keeper has been given since stays, and is reported.
    """
    keeper = db.get(Photo, keeper_of(pair, loser.id))
    if keeper is None:
        raise RuntimeError("a merged pair lost its keeper")
    kept: list[str] = []
    due, done = _bring_backs_back(db, pair, keeper, loser)
    if due and not done:
        kept.append("back")
    changes = db.scalars(
        select(ChangeLog)
        .where(ChangeLog.batch_id == pair.merged_batch_id, ChangeLog.photo_id == keeper.id)
        .order_by(ChangeLog.changed_at.desc(), ChangeLog.id.desc())
        .execution_options(populate_existing=True)
    )  # no batch id, no rows
    batch = uuid.uuid4()
    undone = done
    for change in changes:
        if field_value(keeper, change.field) != change.new_value:
            kept.append(change.field)
            continue
        try:
            write_field(db, keeper, change.field, change.old_value, user.id, batch)
        except LookupError:  # an album that is gone
            kept.append(change.field)
            continue
        undone = True
    if undone:
        keeper.version += 1
    pair.state, pair.merged_at, pair.merged_batch_id = "open", None, None
    pair.merged_back_side_id = pair.merged_displaced_back_side_id = None
    return KeptChange(photo_id=keeper.id, fields=sorted(kept)) if kept else None
