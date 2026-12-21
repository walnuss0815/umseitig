import uuid
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from umseitig.ai.rows import hold_rotations, seat_rotations
from umseitig.ai.schedule import enqueue_photo_readings, enqueue_readings
from umseitig.analysis.schedule import schedule_search
from umseitig.imports.schemas import (
    BulkIn,
    BulkOut,
    BulkPhoto,
    BulkSide,
    CheckOut,
    ConfirmIn,
    DiscardAllIn,
    SessionOut,
    SideAction,
    UnsessionedOut,
    WarningOut,
)
from umseitig.imports.sessions import (
    _lock_session,
    _loose_sides,
    _loose_warnings,
    _settle,
    _show_clean,
    _side_out,
    delete_photos,
    load_rows,
    session_out,
)
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    ImportLoad,
    ImportSession,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    User,
)
from umseitig.models import now as utcnow


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


def _lock_file(db: Session, file_id: UUID) -> SourceFile | None:
    db.execute(
        update(SourceFile)
        .where(SourceFile.id == file_id)
        .values(state=SourceFile.state, updated_at=SourceFile.updated_at)
        .execution_options(synchronize_session=False)
    )
    return db.scalars(
        select(SourceFile).where(SourceFile.id == file_id).execution_options(populate_existing=True)
    ).first()


def _lock_load(db: Session, session_id: UUID, number: int | None) -> ImportLoad | None:
    if _lock_session(db, session_id) is None:
        return None
    return db.scalars(
        select(ImportLoad)
        .where(ImportLoad.session_id == session_id, ImportLoad.number == number)
        .execution_options(populate_existing=True)
    ).first()


def _lock(db: Session, side: PhotoSide) -> None:
    """Serialises the actions on one load (one file without a session); refuses open loads."""
    file = db.get_one(SourceFile, side.source_file_id)
    if file.session_id is None:
        _lock_file(db, file.id)
        return
    load = _lock_load(db, file.session_id, file.load_number)
    if load is None or load.closed_at is None:
        raise _refuse(409, "load_open")


def _locked_photo(db: Session, photo_id: UUID, version: int | None) -> Photo:
    photo = db.scalars(
        select(Photo)
        .where(Photo.id == photo_id, Photo.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if photo is None:
        raise _refuse(404, "not_found")
    if photo.version != version:
        raise _refuse(409, "version_conflict")
    return photo


def _sides_of(db: Session, photo: Photo) -> dict[str, PhotoSide]:
    sides = db.scalars(
        select(PhotoSide)
        .where(PhotoSide.photo_id == photo.id)
        .execution_options(populate_existing=True)
    )
    return {s.kind: s for s in sides}


def _open_photo(db: Session, photo_id: UUID, version: int) -> tuple[Photo, dict[str, PhotoSide]]:
    """The photo with its sides, read after the load is locked, so the version is current."""
    front = db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo_id, PhotoSide.kind == "front")
    ).first()
    if front is None:
        raise _refuse(404, "not_found")
    _lock(db, front)
    photo = _locked_photo(db, photo_id, version)
    return photo, _sides_of(db, photo)


def _open_side(db: Session, body: SideAction) -> PhotoSide:
    """The side as the client saw it: same photo, same photo version."""
    side = db.get(PhotoSide, body.side_id)
    if side is None:
        raise _refuse(404, "not_found")
    _lock(db, side)
    db.refresh(side)
    if side.discarded_at is not None:
        raise _refuse(409, "version_conflict")  # someone discarded it since the client looked
    if side.photo_id != body.photo_id:
        raise _refuse(409, "version_conflict")
    if side.photo_id is not None:
        _locked_photo(db, side.photo_id, body.version)
    return side


def check_out(db: Session, data_dir: Path) -> CheckOut:
    sessions = db.scalars(
        select(ImportSession)
        .where(ImportSession.state == "checking")
        .order_by(ImportSession.started_at)
    )
    sides = _loose_sides(db)
    names = {
        f.id: f.original_name
        for f in db.scalars(
            select(SourceFile).where(SourceFile.id.in_({s.source_file_id for s in sides}))
        )
    }
    return CheckOut(
        sessions=[session_out(db, s, data_dir) for s in sessions],
        unsessioned=UnsessionedOut(
            waiting_backs=[
                _side_out(s, names[s.source_file_id], data_dir)
                for s in sides
                if s.kind == "back" and s.photo_id is None
            ],
            warnings=[
                WarningOut(code=w.code, side_id=w.side_id, file_id=s.source_file_id)
                for s, w in _loose_warnings(sides)
            ],
        ),
    )


def _resettle(db: Session, sides: Sequence[PhotoSide]) -> None:
    db.flush()
    files = list(
        db.scalars(select(SourceFile).where(SourceFile.id.in_({s.source_file_id for s in sides})))
    )
    for session_id in {f.session_id for f in files if f.session_id}:
        _settle(db, db.get_one(ImportSession, session_id))
    loose = [f.id for f in files if f.session_id is None]
    if loose:
        _show_clean(db, loose)


def _finish(db: Session, sides: Sequence[PhotoSide], data_dir: Path) -> SessionOut | CheckOut:
    _resettle(db, sides)
    # a side that changed kind or photo is read as what it is now, if its photo is shown
    enqueue_readings(db, [s.id for s in sides])
    first = db.get_one(SourceFile, sides[0].source_file_id)
    if first.session_id is not None:
        return session_out(db, db.get_one(ImportSession, first.session_id), data_dir)
    return check_out(db, data_dir)


def _front_and_back(sides: dict[str, PhotoSide]) -> tuple[PhotoSide, PhotoSide]:
    if "back" not in sides:
        raise _refuse(409, "no_back")
    return sides["front"], sides["back"]


def swap(db: Session, photo_id: UUID, version: int, data_dir: Path) -> SessionOut | CheckOut:
    photo, sides = _open_photo(db, photo_id, version)
    front, back = _front_and_back(sides)
    held = hold_rotations(db, [front, back])
    # one step at a time: a photo may never hold two sides of one kind, not even for a moment
    back.photo_id = None
    db.flush()
    front.kind = "back"
    db.flush()
    back.kind, back.photo_id = "front", photo.id
    # the positions go along, so a front stays on an even position and a back on an odd one
    front.position, back.position = back.position, front.position
    seat_rotations(db, held, [front, back])
    photo.version += 1
    return _finish(db, [front, back], data_dir)


def no_back(db: Session, photo_id: UUID, version: int, data_dir: Path) -> SessionOut | CheckOut:
    photo, sides = _open_photo(db, photo_id, version)
    front, back = _front_and_back(sides)
    held = hold_rotations(db, [back])
    back.photo_id = None
    seat_rotations(db, held, [back])
    photo.version += 1
    return _finish(db, [front, back], data_dir)


def attach(
    db: Session, photo_id: UUID, version: int, side_id: UUID, data_dir: Path
) -> SessionOut | CheckOut:
    photo, found = _open_photo(db, photo_id, version)
    back = db.get(PhotoSide, side_id)
    if back is None:
        raise _refuse(404, "not_found")
    here = db.get_one(SourceFile, found["front"].source_file_id)
    there = db.get_one(SourceFile, back.source_file_id)
    same = (
        here.id == there.id or (there.added_back and there.session_id is None)
        if here.session_id is None
        else (here.session_id, here.load_number) == (there.session_id, there.load_number)
    )
    if not same:
        raise _refuse(409, "not_applicable")
    db.refresh(back)
    if back.discarded_at is not None:
        raise _refuse(404, "not_found")
    if "back" in found:
        raise _refuse(409, "has_back")
    if back.kind != "back" or back.photo_id is not None:
        raise _refuse(409, "not_waiting")
    back.photo_id = photo.id
    seat_rotations(db, {}, [back])
    photo.version += 1
    return _finish(db, [found["front"], back], data_dir)


def discard(db: Session, user: User, body: SideAction, data_dir: Path) -> SessionOut | CheckOut:
    side = _open_side(db, body)
    if side.kind not in ("front", "back"):
        raise _refuse(409, "not_applicable")
    others: list[PhotoSide] = []
    if side.photo_id is not None:
        photo = db.get_one(Photo, side.photo_id)
        photo.version += 1
        if side.kind == "front":
            photo.deleted_at, photo.deleted_by = utcnow(), user.id
            others = [s for s in _sides_of(db, photo).values() if s is not side]
    side.kind, side.photo_id = "pending", None
    side.discarded_at, side.discarded_by = utcnow(), user.id
    db.flush()
    for s in others:
        s.photo_id = None  # the back of a trashed front waits for a new front
    return _finish(db, [side, *others], data_dir)


Resolved = tuple[BulkPhoto | BulkSide, PhotoSide, SourceFile]


def _find(db: Session, item: BulkPhoto | BulkSide) -> tuple[PhotoSide | None, HTTPException | None]:
    """The side an item names, and what is wrong with it; a side is returned even when it is."""
    if isinstance(item, BulkPhoto):
        side = db.scalars(
            select(PhotoSide)
            .where(PhotoSide.photo_id == item.photo_id, PhotoSide.kind == "front")
            .execution_options(populate_existing=True)
        ).first()
        if side is not None:
            return side, None
        if db.get(Photo, item.photo_id) is not None:  # gone since the client looked
            return None, _refuse(409, "version_conflict")
        return None, _refuse(404, "not_found")
    side = db.get(PhotoSide, item.side_id, populate_existing=True)
    if side is None:
        return None, _refuse(404, "not_found")
    if side.discarded_at is not None:
        return side, _refuse(409, "version_conflict")
    if side.kind != "back" or side.photo_id is not None:
        return side, _refuse(409, "not_applicable")
    return side, None


def _resolve(db: Session, items: Sequence[BulkPhoto | BulkSide], final: bool) -> list[Resolved]:
    """Without `final` this reads unlocked data: problems are skipped, not reported."""
    found: list[Resolved] = []
    seen: dict[UUID, int | None] = {}
    for item in items:
        key = item.photo_id if isinstance(item, BulkPhoto) else item.side_id
        version = item.version if isinstance(item, BulkPhoto) else None
        if key in seen:
            if seen[key] != version:  # one photo has one version: one of the two is stale
                raise _refuse(409, "version_conflict")
            continue
        seen[key] = version
        side, error = _find(db, item)
        if error is not None and final:
            raise error
        if side is not None:  # also with an error: its session is locked, the final pass decides
            file = db.get_one(SourceFile, side.source_file_id, populate_existing=True)
            found.append((item, side, file))
    return found


def _lock_targets(found: Sequence[Resolved]) -> list[tuple[UUID, bool]]:
    """What to lock, in one global order: a session row, or the row of a file without session."""
    return sorted({(f.session_id or f.id, f.session_id is None) for _, _, f in found})


def _change(
    db: Session, action: str, user: User, photo: Photo | None, sides: Sequence[PhotoSide]
) -> bool:
    if action == "discard":
        for s in sides:
            s.kind, s.photo_id = "pending", None
            s.discarded_at, s.discarded_by = utcnow(), user.id
        if photo is not None:
            photo.deleted_at, photo.deleted_by = utcnow(), user.id
        return True
    if action == "no_back":
        back = next((s for s in sides if s.kind == "back" and photo is not None), None)
        if back is None:
            return False
        held = hold_rotations(
            db, [back]
        )  # dropped: a waiting back has no photo, see seat_rotations
        back.photo_id = None
        seat_rotations(db, held, [back])
        return True
    flagged = [s for s in sides if s.is_blank or s.looks_like_photo]
    for s in flagged:
        s.is_blank, s.looks_like_photo = False, False
    return bool(flagged)


def bulk(db: Session, user: User, body: BulkIn) -> BulkOut:
    targets = _lock_targets(_resolve(db, body.items, final=False))
    for target, loose in targets:
        if (_lock_file if loose else _lock_session)(db, target) is None:
            raise _refuse(404, "not_found")
    found = _resolve(db, body.items, final=True)  # only what is read under the locks is current
    if not set(_lock_targets(found)) <= set(targets):
        raise _refuse(409, "version_conflict")  # an item moved to a session not locked meanwhile
    for session_id, number in {(f.session_id, f.load_number) for _, _, f in found if f.session_id}:
        load = db.get(ImportLoad, (session_id, number), populate_existing=True)
        if load is None or load.closed_at is None:
            raise _refuse(409, "load_open")
    photos = {
        item.photo_id: _locked_photo(db, item.photo_id, item.version)
        for item in sorted(
            (i for i, _, _ in found if isinstance(i, BulkPhoto)), key=lambda i: i.photo_id
        )
    }
    changed = 0
    for item, side, _ in found:
        photo = photos[item.photo_id] if isinstance(item, BulkPhoto) else None
        sides = list(_sides_of(db, photo).values()) if photo else [side]
        if _change(db, body.action, user, photo, sides):
            changed += 1
            if photo is not None:
                photo.version += 1
    _resettle(db, [side for _, side, _ in found])
    return BulkOut(changed=changed)


def discard_all(db: Session, user: User, body: DiscardAllIn, data_dir: Path) -> SessionOut:
    session = _lock_session(db, body.session_id)
    if session is None:
        raise _refuse(404, "not_found")
    rows = load_rows(db, session.id)
    numbers = list(rows.loads) if body.number is None else [body.number]
    if any(n not in rows.loads for n in numbers):
        raise _refuse(404, "not_found")
    if any(rows.loads[n].closed_at is None for n in numbers):
        raise _refuse(409, "load_open")
    files = {f.id for f in rows.files.values() if f.load_number in numbers}
    sides = [s for s in rows.sides if s.source_file_id in files and s.kind != "envelope"]
    photos = db.scalars(
        select(Photo)
        .where(Photo.id.in_({s.photo_id for s in sides if s.photo_id}), Photo.deleted_at.is_(None))
        .order_by(Photo.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for photo in photos:
        photo.deleted_at, photo.deleted_by = utcnow(), user.id
        photo.version += 1
    for s in sides:
        s.kind, s.photo_id = "pending", None
        s.discarded_at, s.discarded_by = utcnow(), user.id
    db.flush()
    _settle(db, session)
    return session_out(db, session, data_dir)


def shift(db: Session, body: SideAction, data_dir: Path) -> SessionOut | CheckOut:
    side = _open_side(db, body)
    file = db.get_one(SourceFile, side.source_file_id)
    session = db.get(ImportSession, file.session_id) if file.session_id else None
    if (
        session is None
        or session.pairing_mode != "scan_order"
        or side.kind not in ("front", "back")
        or side.position is None
    ):
        raise _refuse(409, "not_applicable")
    rows = load_rows(db, session.id)
    in_load = {f.id for f in rows.files.values() if f.load_number == file.load_number}
    sides = [s for s in rows.sides if s.source_file_id in in_load and s.kind != "envelope"]
    placed = [s for s in sides if s.position is not None]
    moving = [s for s in placed if (s.position or 0) >= side.position]
    doomed = {s.photo_id for s in moving if s.photo_id is not None}
    # the shift rebuilds the photos from this position on, also ones edited in the library since
    edited = (
        select(ChangeLog.photo_id)
        .where(ChangeLog.photo_id.in_(doomed))
        .union(select(PhotoTag.photo_id).where(PhotoTag.photo_id.in_(doomed)))
    )
    if db.scalar(edited.limit(1)) is not None:
        raise _refuse(409, "photos_edited")
    for s in moving:
        s.position = (s.position or 0) + 1
    # A back added by hand has no position, but its photo goes, so it is affected as well.
    affected = [s for s in sides if s in moving or s.photo_id in doomed]
    # what stays behind keeps its kind: a back never turns into a photo on its own
    was = {s.id: s.kind for s in affected if s not in moving}
    slots = list(
        db.scalars(
            select(AlbumPhoto.position)
            .where(AlbumPhoto.photo_id.in_(doomed))
            .order_by(AlbumPhoto.position)
        )
    )
    held = hold_rotations(db, affected, suggestions=False)  # the suggestions go with the photos
    for s in affected:
        s.kind, s.photo_id = "pending", None
    db.flush()
    db.execute(
        update(Album)
        .where(Album.cover_side_id.in_([s.id for s in affected]))
        .values(cover_side_id=None, version=Album.version + 1)
    )
    delete_photos(db, doomed)

    end = 0
    if session.album_id is not None:
        top = db.scalar(
            select(func.max(AlbumPhoto.position)).where(AlbumPhoto.album_id == session.album_id)
        )
        end = 0 if top is None else top + 1
    by_position = {s.position: s for s in affected if s.position is not None}
    last = max(s.position or 0 for s in placed)
    for position in sorted(by_position):
        s = by_position[position]
        if s.kind != "pending":
            continue  # already taken as the back of the front before it
        is_front = was[s.id] == "front" if s.id in was else position % 2 == 0 and position != last
        if is_front:
            photo = Photo(
                id=uuid.uuid7(),
                origin_album_id=session.album_id,
                scanned_at=rows.files[s.source_file_id].first_seen_at,
                visible=session.state == "closed",
            )
            db.add(photo)
            db.flush()
            s.kind, s.photo_id = "front", photo.id
            partner = by_position.get(position + 1)
            if partner is not None:
                partner.kind, partner.photo_id = "back", photo.id
            if session.album_id is not None:
                if not slots:
                    slots.append(end)
                    end += 1
                db.add(
                    AlbumPhoto(album_id=session.album_id, photo_id=photo.id, position=slots.pop(0))
                )
        else:
            s.kind = "back"  # a back without its front waits
    for s in affected:
        if s.position is None:
            s.kind = "back"  # an added back stays a waiting back
    seat_rotations(db, held, affected)
    if session.state == "closed":  # the new photos are visible at once
        enqueue_photo_readings(db, [s.photo_id for s in affected if s.photo_id])
        schedule_search(db)
    return _finish(db, affected, data_dir)


def confirm(db: Session, user: User, body: ConfirmIn, data_dir: Path) -> SessionOut | CheckOut:
    if body.file_id is not None:
        return _confirm_file(db, body.file_id, data_dir)
    load = _lock_load(db, body.session_id, body.number) if body.session_id else None
    session = db.get(ImportSession, body.session_id) if body.session_id else None
    if session is None or load is None:
        raise _refuse(404, "not_found")
    if load.closed_at is None:
        raise _refuse(409, "load_open")
    load.confirmed_by, load.confirmed_at = user.id, utcnow()
    db.flush()
    _settle(db, session)
    return session_out(db, session, data_dir)


def _confirm_file(db: Session, file_id: UUID, data_dir: Path) -> CheckOut:
    file = _lock_file(db, file_id)
    if file is None or file.state != "imported":
        raise _refuse(404, "not_found")
    if file.session_id is not None:
        raise _refuse(409, "not_applicable")
    sides = list(
        db.scalars(
            select(PhotoSide)
            .where(PhotoSide.source_file_id == file.id, PhotoSide.discarded_at.is_(None))
            .execution_options(populate_existing=True)
        )
    )
    if not sides:
        raise _refuse(404, "not_found")
    for s in sides:
        s.is_blank, s.looks_like_photo = False, False
    db.flush()
    _show_clean(db, [file.id])
    return check_out(db, data_dir)
