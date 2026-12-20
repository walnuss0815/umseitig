import base64
import binascii
import json
import uuid
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from umseitig.ai.rows import move_backs
from umseitig.ai.suggest import queue_after_merge
from umseitig.library.history import TEXT_FIELDS, field_value, side_of, tag_key
from umseitig.library.photos import (
    _lock_albums_of,
    lock_albums,
    lock_photos,
    photo_out,
    photo_outs,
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
from umseitig.models import Album, AlbumPhoto, ChangeLog, DuplicatePair, Photo, PhotoSide, User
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


def _visible() -> tuple[Any, Any, list[Any], Any]:
    """The two photo aliases, their joins, and the filter of the pairs the list shows."""
    pa, pb = aliased(Photo), aliased(Photo)
    shown = and_(
        DuplicatePair.state == "open",
        pa.visible.is_(True),
        pa.deleted_at.is_(None),
        pb.visible.is_(True),
        pb.deleted_at.is_(None),
    )
    joined = [(pa, pa.id == DuplicatePair.photo_a), (pb, pb.id == DuplicatePair.photo_b)]
    return pa, pb, joined, shown


def open_count(db: Session) -> int:
    _, _, joined, shown = _visible()
    count = db.scalar(
        select(func.count())
        .select_from(DuplicatePair)
        .join(*joined[0])
        .join(*joined[1])
        .where(shown)
    )
    return count or 0


def page(db: Session, *, cursor: str | None, limit: int) -> DuplicatePage:
    pa, pb, joined, shown = _visible()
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
    rows = db.execute(query.options(selectinload(pa.tags), selectinload(pb.tags))).all()
    shown_rows = rows[:limit]
    outs = iter(photo_outs(db, [p for _, a, b in shown_rows for p in (a, b)], quality=True))
    items = [
        DuplicateOut(
            a=next(outs),
            b=next(outs),
            kind=pair.kind,
            distance=pair.distance,
            rotation=pair.rotation,
            suggested_keep=pair.suggested_keep,
        )
        for pair, _, _ in shown_rows
    ]
    more = len(rows) > limit
    return DuplicatePage(
        items=items,
        next_cursor=_cursor(rows[limit - 1][0]) if more else None,
        open_count=open_count(db),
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


def reopen(db: Session, a: uuid.UUID, b: uuid.UUID) -> None:
    """Takes back "not a duplicate"; an open pair stays open."""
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
    pair.state = "open"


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
    move_backs(db, [(mine.id, mine_owner, their_owner), (theirs.id, their_owner, mine_owner)])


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
    if len(photos) != 2 or not all(usable(p) for p in photos.values()):
        raise refuse(404, "not_found")
    sent = {a: body.versions.a, b: body.versions.b}
    stale = sorted(str(i) for i in key if photos[i].version != sent[i])
    if stale:
        raise refuse(409, "version_conflict", photo_ids=stale)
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
    for field in take:  # what the keeper takes from the other photo is `merged`, never replaced
        logged |= write_field(db, keeper, field, values[field][1], user.id, batch, "merged")
    tags = [t.name for t in keeper.tags] + [t.name for t in other.tags]
    logged |= write_field(db, keeper, "tags", tags, user.id, batch)
    albums = sorted(set(field_value(keeper, "albums")) | set(field_value(other, "albums")))
    logged |= write_field(db, keeper, "albums", albums, user.id, batch)

    moved = False
    pair.merged_back_side_id = pair.merged_displaced_back_side_id = None
    if other_back and not keeper_back:
        other_back.photo_id = keeper.id
        db.flush()
        move_backs(db, [(other_back.id, other.id, keeper.id)])
        pair.merged_back_side_id = other_back.id
        moved = True
    elif keeper_back and other_back and choices["back"] == "other":
        _exchange(db, keeper_back, other_back, keeper.id, other.id)
        pair.merged_back_side_id, pair.merged_displaced_back_side_id = other_back.id, keeper_back.id
        moved = True

    stamp = utcnow()
    if logged or moved:
        keeper.version += 1
    other.deleted_at, other.deleted_by, other.version = stamp, user.id, other.version + 1
    pair.state, pair.merged_at, pair.merged_keep = "merged", stamp, keeper.id
    pair.merged_batch_id = batch if logged else None
    db.flush()
    if logged or moved:
        queue_after_merge(db, keeper)  # a moved back brings its readings along
    return MergeOut(
        photo=photo_out(db, keeper, quality=True),
        trashed_id=other.id,
        batch_id=pair.merged_batch_id,
    )


# --- undo ------------------------------------------------------------------------------------


def keeper_of(pair: DuplicatePair) -> uuid.UUID:
    if pair.merged_keep is None:
        raise RuntimeError("the pair is not merged")
    return pair.merged_keep


def merged_into(
    db: Session, photos: Sequence[Photo], *, lock: bool = False
) -> dict[uuid.UUID, DuplicatePair]:
    """The merged pair of each of these trashed photos that a merge put there.

    The pair rows are read, and with `lock` locked, in key order.
    """
    trashed = {p.id for p in photos if p.deleted_at is not None}
    if not trashed:
        return {}
    query = (
        select(DuplicatePair)
        .where(
            DuplicatePair.state == "merged",
            or_(DuplicatePair.photo_a.in_(trashed), DuplicatePair.photo_b.in_(trashed)),
        )
        .order_by(DuplicatePair.photo_a, DuplicatePair.photo_b)
        .execution_options(populate_existing=True)
    )
    found: dict[uuid.UUID, DuplicatePair] = {}
    for pair in db.scalars(query.with_for_update() if lock else query):
        for photo_id in (pair.photo_a, pair.photo_b):
            if photo_id in trashed and photo_id != pair.merged_keep:
                found[photo_id] = pair
    return found


def _loser_of(pair: DuplicatePair) -> uuid.UUID:
    return pair.photo_a if pair.merged_keep == pair.photo_b else pair.photo_b


def pending_backs(
    db: Session, keeper_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Per keeper the photos whose back it still holds from a merge, so that deleting the keeper
    for good would take the back of a photo in the trash with it."""
    found: dict[uuid.UUID, list[uuid.UUID]] = {}
    if not keeper_ids:
        return found
    rows = db.scalars(
        select(DuplicatePair)
        .join(PhotoSide, PhotoSide.id == DuplicatePair.merged_back_side_id)
        .where(
            DuplicatePair.state == "merged",
            DuplicatePair.merged_keep.in_(keeper_ids),
            PhotoSide.photo_id == DuplicatePair.merged_keep,
            PhotoSide.kind == "back",
        )
        .order_by(DuplicatePair.photo_a, DuplicatePair.photo_b)
    )
    for pair in rows:
        found.setdefault(keeper_of(pair), []).append(_loser_of(pair))
    return found


def order_undo(
    db: Session, merges: dict[uuid.UUID, DuplicatePair], requested: Collection[uuid.UUID]
) -> tuple[list[tuple[uuid.UUID, DuplicatePair]], list[uuid.UUID]]:
    """The merges newest first, and the trashed photos of later merges that block them.

    A merge is undone onto what the keeper is after the later merges, so those come first: the
    trashed photo of a later merge of the same keeper must be in the same request.
    """
    start = datetime.min.replace(tzinfo=UTC)
    ordered = sorted(merges.items(), key=lambda m: (m[1].merged_at or start, m[0]), reverse=True)
    keepers = {keeper_of(pair) for _, pair in ordered}
    merged = db.scalars(
        select(DuplicatePair).where(
            DuplicatePair.state == "merged",
            or_(DuplicatePair.photo_a.in_(keepers), DuplicatePair.photo_b.in_(keepers)),
        )
    ).all()
    blocking: set[uuid.UUID] = set()
    for _, pair in ordered:
        keeper = keeper_of(pair)
        blocking |= {
            _loser_of(p)
            for p in merged
            if keeper in (p.photo_a, p.photo_b)
            and p.merged_at is not None
            and pair.merged_at is not None
            and p.merged_at > pair.merged_at
        } - set(requested)
    return ordered, sorted(blocking)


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
        move_backs(db, [(came.id, keeper.id, loser.id)])
        return True, True
    went = db.get(PhotoSide, pair.merged_displaced_back_side_id)
    if went is None or went.photo_id != loser.id or went.kind != "back":
        return True, False
    _exchange(db, came, went, keeper.id, loser.id)
    return True, True


def _set_after_undo(db: Session, field: str, change: ChangeLog, current: list[str]) -> list[str]:
    """What the keeper has now, without what the merge added and with what it took away."""
    old, new = change.old_value or [], change.new_value or []
    if field == "tags":
        keys = tag_key
        added = {keys(n) for n in new} - {keys(n) for n in old}
        removed = [n for n in old if keys(n) not in {keys(m) for m in new}]
        return [n for n in current if keys(n) not in added] + removed
    result = (set(current) - (set(new) - set(old))) | (set(old) - set(new))
    ids = [uuid.UUID(i) for i in result]
    return sorted(str(i) for i in db.scalars(select(Album.id).where(Album.id.in_(ids))))


def undo_merge(db: Session, user: User, pair: DuplicatePair, loser: Photo) -> KeptChange | None:
    """Puts the keeper back as it was before the merge as far as it still is as the merge left it.

    What the keeper has been given since stays, and is reported; tags and albums are sets, what
    the merge added goes and the rest stays. The keeper may be in the trash or hidden by now, it
    is undone all the same, so that a restored photo never lacks the back the merge took from it.

    The values the merge took carry the origin `merged`; the old ones that come back count as
    `manual`, and a field that goes empty again loses its origin, as for any undo (ai/origin.py).
    The backs take their rotation origin and suggestions along.
    """
    keeper = db.get(Photo, keeper_of(pair))
    if keeper is None:
        raise RuntimeError("a merged pair lost its keeper")
    kept: list[str] = []
    due, done = _bring_backs_back(db, pair, keeper, loser)
    if due and not done:
        kept.append("back")
    changes: Sequence[ChangeLog] = []
    if pair.merged_batch_id is not None:  # None would match every change the keeper ever had
        changes = db.scalars(
            select(ChangeLog)
            .where(ChangeLog.batch_id == pair.merged_batch_id, ChangeLog.photo_id == keeper.id)
            .order_by(ChangeLog.changed_at.desc(), ChangeLog.id.desc())
            .execution_options(populate_existing=True)
        ).all()
    batch = uuid.uuid4()
    undone = done
    for change in changes:
        current = field_value(keeper, change.field)
        value: Any
        if change.field in ("tags", "albums"):
            value = _set_after_undo(db, change.field, change, current)
        elif current == change.old_value:
            continue
        elif current != change.new_value:
            kept.append(change.field)
            continue
        else:
            value = change.old_value
        undone |= write_field(db, keeper, change.field, value, user.id, batch)
    if undone:
        keeper.version += 1
        queue_after_merge(db, keeper)
    queue_after_merge(db, loser)
    pair.state, pair.merged_at, pair.merged_batch_id, pair.merged_keep = "open", None, None, None
    pair.merged_back_side_id = pair.merged_displaced_back_side_id = None
    return KeptChange(photo_id=keeper.id, fields=sorted(kept)) if kept else None
