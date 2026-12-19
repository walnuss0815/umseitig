import uuid
from datetime import UTC, datetime
from typing import Annotated, get_args

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.imports.folders import folder_error_code
from umseitig.imports.schemas import (
    AlbumRef,
    ImportStatus,
    ModeIn,
    SessionIn,
    SessionOut,
    SessionState,
    SessionSummary,
)
from umseitig.imports.sessions import (
    enqueue_session_pairing,
    folder_errors,
    session_out,
    session_summary,
    switch_mode,
)
from umseitig.models import Album, ImportSession, User

router = APIRouter(prefix="/api/v1")

Editor = Annotated[User, Depends(require_role(Role.editor))]
STATES = set(get_args(SessionState))


def _get(db: DbSession, session_id: uuid.UUID) -> ImportSession:
    session = db.get(ImportSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="not_found")
    return session


@router.post("/sessions", status_code=201)
def start_session(body: SessionIn, user: Editor, db: DbSession, request: Request) -> SessionOut:
    taken = HTTPException(status_code=409, detail="session_open")
    open_session = select(ImportSession.id).where(
        ImportSession.user_id == user.id,
        ImportSession.kind == "folder",
        ImportSession.state.in_(("active", "stopping")),
    )
    if db.scalars(open_session).first() is not None:
        raise taken
    if body.album_id is not None:
        album = db.get(Album, body.album_id)
        if album is None:
            raise HTTPException(status_code=404, detail="album_not_found")
    else:
        album = Album(name=body.album_name or "")
        db.add(album)
        db.flush()
    session = ImportSession(
        user_id=user.id,
        album_id=album.id,
        kind="folder",
        pairing_mode=body.pairing_mode,
        expects_envelope=body.expects_envelope,
    )
    db.add(session)
    try:
        db.flush()
    except IntegrityError:
        raise taken from None
    return session_out(db, session, request.app.state.settings.data_dir)


@router.post("/sessions/{session_id}/stop")
def stop_session(
    session_id: uuid.UUID, user: Editor, db: DbSession, request: Request
) -> SessionOut:
    session = _get(db, session_id)
    if session.user_id != user.id and user.role != Role.admin:
        raise HTTPException(status_code=403, detail="not_owner")
    if session.state == "active":
        session.state = "stopping"
        session.stopped_at = datetime.now(UTC)
        enqueue_session_pairing(db, session.id)
    return session_out(db, session, request.app.state.settings.data_dir)


@router.post("/sessions/{session_id}/mode")
def set_session_mode(
    session_id: uuid.UUID, body: ModeIn, user: Editor, db: DbSession, request: Request
) -> SessionOut:
    switch_mode(db, session_id, body.pairing_mode, user)
    return session_out(db, _get(db, session_id), request.app.state.settings.data_dir)


@router.get("/sessions/{session_id}")
def get_session(session_id: uuid.UUID, _: Editor, db: DbSession, request: Request) -> SessionOut:
    return session_out(db, _get(db, session_id), request.app.state.settings.data_dir)


@router.get("/sessions")
def list_sessions(_: Editor, db: DbSession, state: str | None = None) -> list[SessionSummary]:
    query = select(ImportSession).order_by(ImportSession.started_at.desc()).limit(200)
    if state:
        wanted = state.split(",")
        if not set(wanted) <= STATES:
            raise HTTPException(status_code=422, detail="invalid_state")
        query = query.where(ImportSession.state.in_(wanted))
    return [session_summary(db, s) for s in db.scalars(query)]


@router.get("/albums")
def list_albums(_: Editor, db: DbSession) -> list[AlbumRef]:
    albums = db.scalars(select(Album).order_by(Album.name))
    return [AlbumRef(id=a.id, name=a.name) for a in albums]


@router.get("/import/status")
def import_status(_: Editor, db: DbSession) -> ImportStatus:
    errors = folder_errors(db)
    return ImportStatus(
        folder_errors=errors,
        folder_error_codes={label: folder_error_code(m) for label, m in errors.items()},
    )
