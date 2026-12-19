from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from umseitig.auth.sessions import COOKIE_NAME, resolve_session
from umseitig.db import DbSession
from umseitig.models import User


class Role(StrEnum):
    viewer = "viewer"
    editor = "editor"
    admin = "admin"


_ORDER = list(Role)


def current_user(request: Request, db: DbSession) -> User:
    token = request.cookies.get(COOKIE_NAME)
    user = resolve_session(db, token, datetime.now(UTC)) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="not_authenticated")
    return user


def at_least(role: Role, minimum: Role) -> bool:
    return _ORDER.index(role) >= _ORDER.index(minimum)


def require_role(min_role: Role) -> Callable[..., User]:
    def check(user: Annotated[User, Depends(current_user)]) -> User:
        if not at_least(Role(user.role), min_role):
            raise HTTPException(status_code=403, detail="forbidden")
        return user

    check.__umseitig_role__ = min_role  # type: ignore[attr-defined]
    return check


def public() -> None:
    """Marks a route as open to everyone."""
