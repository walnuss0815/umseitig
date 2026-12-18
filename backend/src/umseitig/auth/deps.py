from datetime import UTC, datetime

from fastapi import HTTPException, Request

from umseitig.auth.sessions import COOKIE_NAME, resolve_session
from umseitig.db import DbSession
from umseitig.models import User


def current_user(request: Request, db: DbSession) -> User:
    token = request.cookies.get(COOKIE_NAME)
    user = resolve_session(db, token, datetime.now(UTC)) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="not_authenticated")
    return user


def public() -> None:
    """Marks a route as open to everyone."""
