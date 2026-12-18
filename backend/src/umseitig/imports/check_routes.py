from typing import Annotated

from fastapi import APIRouter, Depends, Request

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.imports import check
from umseitig.imports.schemas import (
    AttachIn,
    CheckOut,
    ConfirmIn,
    PhotoAction,
    SessionOut,
    SideAction,
)
from umseitig.models import User

router = APIRouter(prefix="/api/v1")

Editor = Annotated[User, Depends(require_role(Role.editor))]


@router.get("/import/check")
def import_check(_: Editor, db: DbSession, request: Request) -> CheckOut:
    return check.check_out(db, request.app.state.settings.data_dir)


@router.post("/pairs/swap")
def swap(body: PhotoAction, _: Editor, db: DbSession, request: Request) -> SessionOut | CheckOut:
    return check.swap(db, body.photo_id, body.version, request.app.state.settings.data_dir)


@router.post("/pairs/no-back")
def no_back(body: PhotoAction, _: Editor, db: DbSession, request: Request) -> SessionOut | CheckOut:
    return check.no_back(db, body.photo_id, body.version, request.app.state.settings.data_dir)


@router.post("/pairs/attach")
def attach(body: AttachIn, _: Editor, db: DbSession, request: Request) -> SessionOut | CheckOut:
    data_dir = request.app.state.settings.data_dir
    return check.attach(db, body.photo_id, body.version, body.side_id, data_dir)


@router.post("/pairs/shift")
def shift(body: SideAction, _: Editor, db: DbSession, request: Request) -> SessionOut | CheckOut:
    return check.shift(db, body.side_id, request.app.state.settings.data_dir)


@router.post("/pairs/discard")
def discard(
    body: SideAction, user: Editor, db: DbSession, request: Request
) -> SessionOut | CheckOut:
    return check.discard(db, user, body.side_id, request.app.state.settings.data_dir)


@router.post("/loads/confirm")
def confirm(body: ConfirmIn, user: Editor, db: DbSession, request: Request) -> SessionOut:
    data_dir = request.app.state.settings.data_dir
    return check.confirm(db, user, body.session_id, body.number, data_dir)
