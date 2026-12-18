import math
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.auth.deps import current_user, public
from umseitig.auth.passwords import (
    DUMMY_HASH,
    PASSWORD_MIN,
    USERNAME_RE,
    normalise_username,
    verify_password,
)
from umseitig.auth.sessions import (
    COOKIE_NAME,
    clear_cookie,
    create_session,
    end_session,
    set_cookie,
)
from umseitig.auth.setup import create_first_admin, users_exist
from umseitig.db import get_db
from umseitig.models import User
from umseitig.users.schemas import UserOut

router = APIRouter(prefix="/api/v1")

DB = Annotated[Session, Depends(get_db)]


class SetupIn(BaseModel):
    username: str = Field(pattern=USERNAME_RE)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=PASSWORD_MIN, max_length=1024)
    language: Literal["de", "en"]


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=1024)


@router.get("/setup", dependencies=[Depends(public)])
def setup_needed(db: DB) -> dict[str, bool]:
    return {"needed": not users_exist(db)}


@router.post("/setup", status_code=201, dependencies=[Depends(public)])
def setup(body: SetupIn, request: Request, response: Response, db: DB) -> UserOut:
    user = create_first_admin(db, body.username, body.display_name, body.password, body.language)
    if user is None:
        raise HTTPException(status_code=409, detail="setup_done")
    set_cookie(response, create_session(db, user), request.app.state.settings)
    return UserOut.from_user(user)


@router.post("/auth/login", dependencies=[Depends(public)])
def login(body: LoginIn, request: Request, response: Response, db: DB) -> UserOut:
    limiter = request.app.state.login_limiter
    username = normalise_username(body.username)
    keys = [f"user:{username}", f"ip:{request.client.host if request.client else 'unknown'}"]
    wait = limiter.retry_after(keys)
    if wait is not None:
        raise HTTPException(
            status_code=429, detail="rate_limited", headers={"Retry-After": str(math.ceil(wait))}
        )
    user = db.scalars(select(User).where(User.username == username)).first()
    stored = user.password_hash if user else None
    valid = verify_password(stored or DUMMY_HASH, body.password)
    if user is None or stored is None or user.disabled_at is not None or not valid:
        limiter.failed(keys)
        raise HTTPException(status_code=401, detail="invalid_credentials")
    limiter.succeeded(keys)
    set_cookie(response, create_session(db, user), request.app.state.settings)
    return UserOut.from_user(user)


@router.post("/auth/logout", status_code=204, dependencies=[Depends(public)])
def logout(request: Request, response: Response, db: DB) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        end_session(db, token)
    clear_cookie(response)


@router.get("/users/me")
def me(user: Annotated[User, Depends(current_user)]) -> UserOut:
    return UserOut.from_user(user)
