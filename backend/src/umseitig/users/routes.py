import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from umseitig.auth.admins import count_admins, is_last_admin
from umseitig.auth.deps import Role, require_role
from umseitig.auth.local_login import require_local_login
from umseitig.auth.oidc_users import forget_kept_admin
from umseitig.auth.passwords import (
    PASSWORD_MIN,
    USERNAME_RE,
    hash_password,
    verify_password,
)
from umseitig.auth.ratelimit import check_blocked, password_keys
from umseitig.auth.sessions import COOKIE_NAME, end_user_sessions
from umseitig.db import DbSession
from umseitig.imports.watcher import ensure_user_folder
from umseitig.models import User
from umseitig.users.schemas import UserOut

router = APIRouter(prefix="/api/v1/users")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Admin = Depends(require_role(Role.admin))

Language = Literal["de", "en"]
NewPassword = Annotated[str, Field(min_length=PASSWORD_MIN, max_length=1024)]
DisplayName = Annotated[str, Field(min_length=1, max_length=100)]
Email = Annotated[str | None, Field(max_length=254)]


class ProfileIn(BaseModel):
    display_name: DisplayName | None = None
    email: Email = None
    language: Language | None = None


class OwnPasswordIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: NewPassword


class PasswordIn(BaseModel):
    new_password: NewPassword


class UserIn(BaseModel):
    username: str = Field(pattern=USERNAME_RE)
    display_name: DisplayName
    email: Email = None
    role: Role
    language: Language
    password: NewPassword


class UserPatch(ProfileIn):
    role: Role | None = None
    disabled: bool | None = None


def _apply(user: User, body: ProfileIn) -> None:
    # display_name and language cannot be null; email can, so it is set when sent explicitly.
    if body.display_name is not None:
        user.display_name = body.display_name
    if body.language is not None:
        user.language = body.language
    if "email" in body.model_fields_set:
        user.email = body.email


def _get(db: DbSession, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="not_found")
    return user


@router.get("/me")
def me(user: Viewer) -> UserOut:
    return UserOut.from_user(user)


@router.patch("/me")
def update_me(body: ProfileIn, user: Viewer) -> UserOut:
    _apply(user, body)
    return UserOut.from_user(user)


@router.post("/me/password", status_code=204, dependencies=[Depends(require_local_login)])
def change_own_password(body: OwnPasswordIn, request: Request, user: Viewer, db: DbSession) -> None:
    limiter = request.app.state.login_limiter
    keys = password_keys(request, user.username)
    check_blocked(request, keys)
    if not user.password_hash or not verify_password(user.password_hash, body.current_password):
        limiter.failed(keys)
        raise HTTPException(status_code=400, detail="wrong_password")
    limiter.succeeded(keys)
    user.password_hash = hash_password(body.new_password)
    end_user_sessions(db, user.id, except_token=request.cookies.get(COOKIE_NAME))


@router.get("", dependencies=[Admin])
def list_users(db: DbSession) -> list[UserOut]:
    return [UserOut.from_user(u) for u in db.scalars(select(User).order_by(User.username))]


@router.post("", status_code=201, dependencies=[Admin, Depends(require_local_login)])
def create_user(body: UserIn, request: Request, db: DbSession) -> UserOut:
    taken = HTTPException(status_code=409, detail="username_taken")
    if db.scalars(select(User.id).where(User.username == body.username)).first() is not None:
        raise taken
    user = User(
        username=body.username,
        display_name=body.display_name,
        email=body.email,
        role=body.role,
        language=body.language,
        password_hash=hash_password(body.password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise taken from None
    ensure_user_folder(request.app.state.settings, user.username)
    return UserOut.from_user(user)


@router.patch("/{user_id}", dependencies=[Admin])
def update_user(user_id: uuid.UUID, body: UserPatch, request: Request, db: DbSession) -> UserOut:
    settings = request.app.state.settings
    user = _get(db, user_id)
    ends_admin = user.role == Role.admin and user.disabled_at is None
    ends_admin = ends_admin and (
        (body.role is not None and body.role != Role.admin) or body.disabled is True
    )
    if ends_admin and is_last_admin(db, user, settings):
        raise HTTPException(status_code=409, detail="last_admin")
    _apply(user, body)
    if body.role is not None:
        user.role = body.role
    if body.disabled is True and user.disabled_at is None:
        user.disabled_at = datetime.now(UTC)
        end_user_sessions(db, user.id)
    elif body.disabled is False:
        user.disabled_at = None
    if ends_admin:
        # SQLite only takes its write lock at the flush, so the recount sees every committed change
        db.flush()
        if count_admins(db, settings) == 0:
            raise HTTPException(status_code=409, detail="last_admin")
    if user.role != Role.admin or user.disabled_at is not None:
        forget_kept_admin(db, user.id)
    return UserOut.from_user(user)


@router.post(
    "/{user_id}/password", status_code=204, dependencies=[Admin, Depends(require_local_login)]
)
def reset_password(user_id: uuid.UUID, body: PasswordIn, db: DbSession) -> None:
    user = _get(db, user_id)
    if user.oidc_subject is not None:
        raise HTTPException(status_code=409, detail="oidc_user")
    user.password_hash = hash_password(body.new_password)
    end_user_sessions(db, user.id)
