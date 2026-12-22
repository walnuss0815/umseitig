import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Engine, and_, delete, select, update
from sqlalchemy.orm import Session

from umseitig.ai.rows import delete_ai_rows
from umseitig.ai.schedule import enqueue_photo_readings, enqueue_readings
from umseitig.analysis.pairs import delete_pairs
from umseitig.analysis.schedule import schedule_search
from umseitig.auth.deps import Role
from umseitig.config import Settings, get_settings
from umseitig.db import make_engine
from umseitig.imports import pairing
from umseitig.imports.folders import (
    FOLDER_ERRORS_KEY,
    GONE,
    GONE_BEFORE_IMPORT,
    INTERNAL,
    error_code,
    folder_error_code,
    user_label,
)
from umseitig.imports.pairing import LoadResult, ScanImage, assign_loads, natural_key, pair_load
from umseitig.imports.schemas import (
    AlbumRef,
    FailedFileOut,
    LoadOut,
    OwnerRef,
    PairOut,
    SessionOut,
    SessionSummary,
    SideOut,
    WarningOut,
)
from umseitig.jobs.queue import Priority, RetryLater, enqueue
from umseitig.jobs.registry import register
from umseitig.library.history import join_album
from umseitig.models import (
    Album,
    AlbumPhoto,
    AppSetting,
    ChangeLog,
    ImportLoad,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    User,
)
from umseitig.models import now as utcnow
from umseitig.storage.previews import preview_relpaths

PENDING = ("seen", "ready")
RECHECK = timedelta(seconds=5)
# An upload row is `ready` only while its request imports it, which takes minutes. Older than this
# and the server died under it. A request that runs longer than this would be failed under its feet.
ABANDONED_AFTER = timedelta(hours=1)


class Rows(NamedTuple):
    files: dict[UUID, SourceFile]
    sides: list[PhotoSide]
    loads: dict[int, ImportLoad]


def load_rows(db: Session, session_id: UUID) -> Rows:
    files = {
        f.id: f
        for f in db.scalars(
            select(SourceFile)
            .where(SourceFile.session_id == session_id)
            .execution_options(populate_existing=True)
        )
    }
    sides = list(
        db.scalars(
            select(PhotoSide)
            .where(PhotoSide.source_file_id.in_(list(files)), PhotoSide.discarded_at.is_(None))
            .execution_options(populate_existing=True)
        )
    )
    sides.sort(key=lambda s: (s.position is None, s.position or 0, s.page_index))
    loads = {
        n.number: n
        for n in db.scalars(select(ImportLoad).where(ImportLoad.session_id == session_id))
    }
    return Rows(files, sides, loads)


def _warnings(mode: str, rows: Rows, number: int) -> list[pairing.Warning]:
    load = rows.loads.get(number)
    if load is None or load.confirmed_at is not None:
        return []
    files = {f.id: f for f in rows.files.values() if f.load_number == number}
    sides = [s for s in rows.sides if s.source_file_id in files]
    backs = {s.photo_id for s in sides if s.kind == "back" and s.photo_id is not None}
    found: list[pairing.Warning] = []
    for side in sides:
        if side.kind == "front":
            if side.is_blank:
                found.append(pairing.Warning("blank_front", side_id=side.id))
            if side.photo_id not in backs and mode == "two_page":
                found.append(pairing.Warning("odd_pages", side_id=side.id))
        elif side.kind == "back":
            if side.photo_id is None:
                code = "odd_count" if mode == "scan_order" else "odd_pages"
                found.append(pairing.Warning(code, side_id=side.id))
            if side.looks_like_photo:
                found.append(pairing.Warning("photo_like_back", side_id=side.id))
    # A file that vanished was renamed or taken away by its writer, which is no failure to check;
    # a refused back never shifted any pair.
    found += [
        pairing.Warning("failed_file", file_id=f.id)
        for f in files.values()
        if f.state == "failed" and f.error not in (GONE, GONE_BEFORE_IMPORT) and not f.added_back
    ]
    return found


def _open_warnings(session: ImportSession, rows: Rows, number: int) -> list[pairing.Warning]:
    # a closed session passed its check; a back added or freed later is not a new problem
    return [] if session.state == "closed" else _warnings(session.pairing_mode, rows, number)


def _loose_warnings(sides: Sequence[PhotoSide]) -> list[tuple[PhotoSide, pairing.Warning]]:
    found = []
    for s in sides:
        if s.kind == "front" and s.is_blank:
            found.append((s, pairing.Warning("blank_front", side_id=s.id)))
        if s.kind == "back" and s.photo_id is None:
            found.append((s, pairing.Warning("odd_pages", side_id=s.id)))
        if s.kind == "back" and s.looks_like_photo:
            found.append((s, pairing.Warning("photo_like_back", side_id=s.id)))
    return found


def _loose_sides(db: Session, file_ids: Sequence[UUID] | None = None) -> list[PhotoSide]:
    query = (
        select(PhotoSide)
        .join(SourceFile, PhotoSide.source_file_id == SourceFile.id)
        .where(
            SourceFile.session_id.is_(None),
            SourceFile.state == "imported",
            PhotoSide.discarded_at.is_(None),
            PhotoSide.kind.in_(("front", "back")),
        )
        .order_by(SourceFile.first_seen_at, SourceFile.original_name, PhotoSide.page_index)
        .execution_options(populate_existing=True)
    )
    if file_ids is not None:
        query = query.where(PhotoSide.source_file_id.in_(file_ids))
    return list(db.scalars(query))


def _show_clean(db: Session, file_ids: list[UUID]) -> None:
    """A file without a session shows its photos exactly while it has no warning."""
    sides = _loose_sides(db, file_ids)
    warned = {s.source_file_id for s, _ in _loose_warnings(sides)}
    for file_id in file_ids:
        ids = [s.photo_id for s in sides if s.source_file_id == file_id and s.photo_id]
        db.execute(
            update(Photo)
            .where(Photo.id.in_(ids))
            .values(visible=file_id not in warned, searched_side_id=None, searched_version=None)
        )
        if file_id not in warned:
            enqueue_photo_readings(db, ids)
    schedule_search(db)


def _scan_images(sides: Sequence[PhotoSide], files: dict[UUID, SourceFile]) -> list[ScanImage]:
    return [
        ScanImage(
            side_id=s.id,
            file_id=s.source_file_id,
            file_name=files[s.source_file_id].original_name,
            first_seen_at=files[s.source_file_id].first_seen_at,
            page_index=s.page_index,
            is_blank=bool(s.is_blank),
            looks_like_photo=bool(s.looks_like_photo),
        )
        for s in sides
    ]


def _write(
    db: Session,
    result: LoadResult,
    sides: dict[UUID, PhotoSide],
    files: dict[UUID, SourceFile],
    album_id: UUID | None,
    visible: bool,
) -> None:
    for n, side_id in enumerate(result.envelope):
        sides[side_id].kind = "envelope"
        sides[side_id].position = n
    position = {side_id: n for n, side_id in enumerate(result.order)}
    photos = [
        Photo(
            id=uuid.uuid7(),
            origin_album_id=album_id,
            scanned_at=files[sides[pair.front].source_file_id].first_seen_at,
            visible=visible,
        )
        for pair in result.pairs
    ]
    db.add_all(photos)
    db.flush()  # the mapper does not know the foreign keys, so the photos go in first
    for pair, photo in zip(result.pairs, photos, strict=True):
        front = sides[pair.front]
        front.kind, front.photo_id, front.position = "front", photo.id, position[pair.front]
        if pair.back is not None:
            back = sides[pair.back]
            back.kind, back.photo_id, back.position = "back", photo.id, position[pair.back]
    if album_id is not None:
        join_album(db, album_id, [p.id for p in photos])
    for side_id in result.waiting_backs:
        sides[side_id].kind, sides[side_id].position = "back", position[side_id]
    db.flush()


def delete_photos(db: Session, photo_ids: Any) -> None:
    """Deletes photos and what hangs on them; their sides must be detached or deleted already."""
    for table in (ChangeLog, PhotoTag, AlbumPhoto):
        db.execute(delete(table).where(table.photo_id.in_(photo_ids)))
    delete_ai_rows(db, photo_ids=list(photo_ids))
    delete_pairs(db, photo_ids)
    db.execute(delete(Photo).where(Photo.id.in_(photo_ids)))


def _reset(db: Session, file_ids: Any, *, keep_envelope: bool = False) -> None:
    """Hard-deletes the provisional photos of these files; their sides become pending again.

    Discarded sides are out of pairing and stay as they are.
    """
    side_filter = and_(PhotoSide.source_file_id.in_(file_ids), PhotoSide.discarded_at.is_(None))
    if keep_envelope:
        side_filter = and_(side_filter, PhotoSide.kind != "envelope")
    photo_ids = list(
        db.scalars(select(PhotoSide.photo_id).where(side_filter, PhotoSide.photo_id.is_not(None)))
    )
    db.execute(
        update(PhotoSide).where(side_filter).values(kind="pending", photo_id=None, position=None)
    )
    delete_photos(db, photo_ids)


def _pair_load_rows(
    db: Session,
    session: ImportSession,
    number: int,
    in_load: list[SourceFile],
    *,
    keep_envelope: bool = False,
) -> None:
    """Pairs the pending sides of one load with the session's mode; the photos start hidden.

    A file added as the back of a photo is no part of the scan order: its sides wait as backs.
    With `keep_envelope` the sides already marked as envelope stay it.
    """
    added = [f.id for f in in_load if f.added_back]
    ready = [f for f in in_load if f.state == "imported" and not f.added_back]
    by_id = {f.id: f for f in in_load}
    sides = {
        s.id: s
        for s in db.scalars(
            select(PhotoSide)
            .where(
                PhotoSide.source_file_id.in_([f.id for f in ready]),
                PhotoSide.discarded_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    }
    envelope_file = None
    if keep_envelope:
        envelope_file = next(
            (s.source_file_id for s in sides.values() if s.kind == "envelope"), None
        )
    elif session.expects_envelope and number == 1 and ready:
        envelope_file = min(
            ready, key=lambda f: (natural_key(f.original_name), f.first_seen_at, f.id)
        ).id
    result = pair_load(
        _scan_images(list(sides.values()), by_id),
        session.pairing_mode,
        envelope_file=envelope_file,
    )
    _write(db, result, sides, by_id, session.album_id, visible=False)
    if result.envelope and session.album_id is not None:
        db.get_one(Album, session.album_id).envelope_side_id = result.envelope[0]
        db.flush()
        enqueue_readings(db, [result.envelope[0]])
    db.execute(
        update(PhotoSide)
        .where(PhotoSide.source_file_id.in_(added), PhotoSide.discarded_at.is_(None))
        .values(kind="back", photo_id=None, position=None)
        .execution_options(synchronize_session=False)
    )


def _lock_session(db: Session, session_id: UUID) -> ImportSession | None:
    """Takes the write lock before anything is read.

    A no-op UPDATE does it on both databases: SQLite only starts its transaction at the first
    write (and `with_for_update` is ignored there), PostgreSQL locks the row. The session row
    serialises every action on a session, so settling it never works on half the picture.
    """
    db.execute(
        update(ImportSession)
        .where(ImportSession.id == session_id)
        .values(state=ImportSession.state, updated_at=ImportSession.updated_at)
        .execution_options(synchronize_session=False)
    )
    return db.scalars(
        select(ImportSession)
        .where(ImportSession.id == session_id)
        .execution_options(populate_existing=True)
    ).first()


def switch_mode(db: Session, session_id: UUID, mode: str, user: User) -> None:
    """Re-pairs a session in the import check with another mode; manual fixes are dropped.

    The photos of a checking session are all hidden and unedited, so they are deleted and made
    anew. The envelope keeps its sides, and the backs added by hand wait to be attached again.
    """
    session = _lock_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="not_found")
    if session.user_id != user.id and user.role != Role.admin:
        raise HTTPException(status_code=403, detail="not_owner")
    if session.state != "checking":
        raise HTTPException(status_code=409, detail="not_applicable")
    session.pairing_mode = mode
    files = list(
        db.scalars(
            select(SourceFile)
            .where(SourceFile.session_id == session_id)
            .execution_options(populate_existing=True)
        )
    )
    _reset(db, [f.id for f in files if f.state in ("imported", "failed")], keep_envelope=True)
    db.execute(
        update(ImportLoad)
        .where(ImportLoad.session_id == session_id)
        .values(confirmed_by=None, confirmed_at=None)
        .execution_options(synchronize_session=False)
    )
    for number in sorted({f.load_number for f in files if f.load_number is not None}):
        in_load = [f for f in files if f.load_number == number]
        _pair_load_rows(db, session, number, in_load, keep_envelope=True)
    db.flush()
    _settle(db, session)


def update_session(
    db: Session, session_id: UUID, now: datetime, pause: timedelta
) -> datetime | None:
    # The lock comes first, so the watcher's conditional attach either waits and finds the
    # session closed, or lands before the files below are read. Released by the caller's commit;
    # nothing slow runs in between.
    session = _lock_session(db, session_id)
    if session is None or session.state in ("checking", "closed"):
        return None
    files = list(
        db.scalars(
            select(SourceFile)
            .where(SourceFile.session_id == session_id)
            .order_by(SourceFile.first_seen_at, SourceFile.id)
        )
    )
    loads = {
        n.number: n
        for n in db.scalars(select(ImportLoad).where(ImportLoad.session_id == session_id))
    }
    closed = {n for n, load in loads.items() if load.closed_at is not None}
    # a file that turns up inside a closed load's time span starts a load of its own
    free = [f for f in files if f.load_number not in closed]
    offset = max(closed, default=0)
    numbers = assign_loads([(f.id, f.first_seen_at) for f in free], pause)
    for f in free:
        f.load_number = numbers[f.id] + offset
    open_numbers = sorted({f.load_number for f in free if f.load_number is not None})
    for number in open_numbers:
        if number not in loads:
            loads[number] = ImportLoad(session_id=session_id, number=number)
            db.add(loads[number])
    for number, load in list(loads.items()):
        if load.closed_at is None and number not in open_numbers:
            db.delete(load)
            del loads[number]
    last_seen = max((f.first_seen_at for f in files), default=None)
    if last_seen is not None and (session.last_file_at is None or last_seen > session.last_file_at):
        session.last_file_at = last_seen
    db.flush()

    imported = [f.id for f in free if f.state in ("imported", "failed")]
    _reset(db, imported)
    no_pending = not any(f.state in PENDING for f in files)
    rerun: list[datetime] = []
    blocked = False  # loads close in order: the closed ones are a prefix, which the numbering needs
    for number in open_numbers:
        in_load = [f for f in free if f.load_number == number]
        _pair_load_rows(db, session, number, in_load)

        last = max(f.first_seen_at for f in in_load)
        waiting = any(f.state in PENDING for f in in_load)
        due = not waiting and (now - last > pause or (session.state == "stopping" and no_pending))
        if due and not blocked:
            loads[number].closed_at = now
        else:
            blocked = True
            if not due:  # a load held back only by an earlier one is looked at when that one is
                rerun.append(now + RECHECK if waiting else last + pause + timedelta(seconds=1))
    db.flush()
    _settle(db, session)
    return min(rerun, default=None)


def _settle(db: Session, session: ImportSession) -> None:
    """stopping -> checking | closed once everything arrived and every load is closed."""
    if session.state not in ("stopping", "checking"):
        return
    rows = load_rows(db, session.id)
    waiting = any(f.state in PENDING for f in rows.files.values())
    if session.state == "stopping" and (
        waiting or any(n.closed_at is None for n in rows.loads.values())
    ):
        return
    if any(_warnings(session.pairing_mode, rows, n) for n in rows.loads):
        session.state = "checking"
        return
    session.state = "closed"
    own = select(PhotoSide.photo_id).where(
        PhotoSide.source_file_id.in_(list(rows.files)), PhotoSide.photo_id.is_not(None)
    )
    db.execute(
        update(Photo)
        .where(Photo.id.in_(own))
        .values(visible=True, searched_side_id=None, searched_version=None)
    )
    enqueue_photo_readings(db, list(db.scalars(own)))
    schedule_search(db)


def update_unsessioned(db: Session, source_file_id: UUID, now: datetime) -> None:
    row = db.get(SourceFile, source_file_id)
    if row is None or row.session_id is not None or row.state != "imported":
        return
    sides = {
        s.id: s
        for s in db.scalars(
            select(PhotoSide)
            .where(PhotoSide.source_file_id == row.id)
            .order_by(PhotoSide.page_index)
        )
    }
    if not sides or any(s.kind != "pending" for s in sides.values()):
        return  # already paired, a person may have changed it since
    result = pair_load(_scan_images(list(sides.values()), {row.id: row}), "two_page")
    _write(db, result, sides, {row.id: row}, None, visible=False)
    _show_clean(db, [row.id])


def enqueue_session_pairing(db: Session, session_id: UUID) -> None:
    job_id = enqueue(
        db,
        "pairing.update",
        {"session_id": str(session_id)},
        priority=Priority.IMPORT,
        dedupe_key=f"pairing:session:{session_id}",
    )
    # a job waiting for a load to close runs now, so new files show up at once
    now = utcnow()
    db.execute(
        update(Job)
        .where(Job.id == job_id, Job.state == "queued", Job.run_after > now)
        .values(run_after=now)
    )


def fail_abandoned_uploads(db: Session, now: datetime) -> None:
    """Fails the upload rows (files of an upload and added backs) left `ready` by a server restart.

    Only the request that created a row imports it, so nothing else would ever finish it. A
    pairing job per session then settles the session, an open one as well as a closed one.
    """
    stale = (SourceFile.channel == "upload") & (SourceFile.state == "ready")
    stale &= SourceFile.last_change_at < now - ABANDONED_AFTER
    sessions = db.scalars(
        update(SourceFile)
        .where(stale)
        .values(state="failed", error=INTERNAL, error_code=error_code(INTERNAL))
        .returning(SourceFile.session_id)
    ).all()
    for session_id in {s for s in sessions if s is not None}:
        enqueue_session_pairing(db, session_id)


def _fingerprint(db: Session, session_id: UUID) -> tuple[str, frozenset[tuple[UUID, str]]]:
    state = db.scalar(select(ImportSession.state).where(ImportSession.id == session_id)) or ""
    files = db.execute(
        select(SourceFile.id, SourceFile.state).where(SourceFile.session_id == session_id)
    )
    return state, frozenset((f.id, f.state) for f in files)


def run_pairing_job(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    if "source_file_id" in payload:
        with Session(engine) as db, db.begin():
            update_unsessioned(db, UUID(payload["source_file_id"]), utcnow())
        return
    session_id = UUID(payload["session_id"])
    pause = timedelta(seconds=settings.load_pause_seconds)
    while True:
        with Session(engine) as db, db.begin():
            before = _fingerprint(db, session_id)
            again = update_session(db, session_id, utcnow(), pause)
        # a file imported or a stop while this ran found the job still running and was
        # deduplicated into it, so look again until nothing changed under our feet
        with Session(engine) as db:
            after = _fingerprint(db, session_id)
        if after == before:
            break
    if again is not None:
        raise RetryLater(max(again - utcnow(), timedelta(seconds=1)))
    if after[0] in ("active", "stopping"):
        # a stop landing after the last look is deduplicated into this running job, so an open
        # session always keeps one job waiting
        raise RetryLater(pause)


@register("pairing.update")
def pairing_update_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        run_pairing_job(engine, settings, payload)
    finally:
        engine.dispose()


def folder_errors(db: Session) -> dict[str, str]:
    row = db.get(AppSetting, FOLDER_ERRORS_KEY)
    return dict(row.value) if row is not None and row.value else {}


def _side_out(side: PhotoSide, file_name: str, data_dir: Path) -> SideOut:
    paths = preview_relpaths(side.id, side.edit_version)

    def url(size: str) -> str | None:
        exists = (data_dir / paths[size]).exists()
        return f"/api/v1/sides/{side.id}/preview/{size}?v={side.edit_version}" if exists else None

    return SideOut(
        id=side.id,
        file_name=file_name,
        page_index=side.page_index,
        is_blank=bool(side.is_blank),
        looks_like_photo=bool(side.looks_like_photo),
        preview_400=url("400"),
        preview_2048=url("2048"),
    )


def _album_ref(db: Session, session: ImportSession) -> AlbumRef | None:
    album = db.get(Album, session.album_id) if session.album_id else None
    return AlbumRef(id=album.id, name=album.name) if album else None


def _owner_ref(owner: User) -> OwnerRef:
    return OwnerRef(id=owner.id, display_name=owner.display_name)


def session_out(db: Session, session: ImportSession, data_dir: Path) -> SessionOut:
    owner = db.get_one(User, session.user_id)
    rows = load_rows(db, session.id)
    photos = {
        p.id: p
        for p in db.scalars(
            select(Photo).where(Photo.id.in_([s.photo_id for s in rows.sides if s.photo_id]))
        )
    }

    def side(s: PhotoSide) -> SideOut:
        return _side_out(s, rows.files[s.source_file_id].original_name, data_dir)

    loads = []
    for number, load in sorted(rows.loads.items()):
        sides = [s for s in rows.sides if rows.files[s.source_file_id].load_number == number]
        backs = {s.photo_id: s for s in sides if s.kind == "back" and s.photo_id}
        loads.append(
            LoadOut(
                number=number,
                closed=load.closed_at is not None,
                confirmed=load.confirmed_at is not None,
                warnings=[
                    WarningOut(code=w.code, side_id=w.side_id, file_id=w.file_id)
                    for w in _open_warnings(session, rows, number)
                ],
                pairs=[
                    PairOut(
                        photo_id=s.photo_id,
                        version=photos[s.photo_id].version,
                        front=side(s),
                        back=side(backs[s.photo_id]) if s.photo_id in backs else None,
                    )
                    for s in sides
                    # a pair whose photo the pairing job just replaced shows up on the next poll
                    if s.kind == "front" and s.photo_id in photos
                ],
                waiting_backs=[side(s) for s in sides if s.kind == "back" and s.photo_id is None],
            )
        )
    envelope_files = {s.source_file_id for s in rows.sides if s.kind == "envelope"}
    scanned = [
        f
        for f in rows.files.values()
        if f.state == "imported" and f.id not in envelope_files and not f.added_back
    ]
    single_pages = (
        session.pairing_mode == "two_page"
        and len(scanned) >= 2  # one single-page file proves nothing
        and all(f.page_count == 1 for f in scanned)
    )
    folder_error = folder_errors(db).get(user_label(owner.username))
    return SessionOut(
        id=session.id,
        kind=session.kind,
        state=session.state,
        pairing_mode=session.pairing_mode,
        expects_envelope=session.expects_envelope,
        album=_album_ref(db, session),
        owner=_owner_ref(owner),
        started_at=session.started_at,
        stopped_at=session.stopped_at,
        last_file_at=session.last_file_at,
        pending_files=sum(f.state in PENDING for f in rows.files.values()),
        failed_files=[
            FailedFileOut(id=f.id, name=f.original_name, error=f.error, code=f.error_code)
            for f in rows.files.values()
            if f.state == "failed"
        ],
        envelope=[side(s) for s in rows.sides if s.kind == "envelope"],
        loads=loads,
        folder_error=folder_error,
        folder_error_code=folder_error_code(folder_error) if folder_error else None,
        mode_hint="single_page_files" if single_pages else None,
    )


def session_summary(db: Session, session: ImportSession) -> SessionSummary:
    rows = load_rows(db, session.id)
    return SessionSummary(
        id=session.id,
        state=session.state,
        kind=session.kind,
        album=_album_ref(db, session),
        owner=_owner_ref(db.get_one(User, session.user_id)),
        started_at=session.started_at,
        photo_count=len({s.photo_id for s in rows.sides if s.photo_id is not None}),
        warning_count=sum(len(_open_warnings(session, rows, n)) for n in rows.loads),
    )
