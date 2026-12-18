from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from umseitig.auth.sessions import COOKIE_NAME, resolve_session
from umseitig.db import get_db
from umseitig.models import User


def current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    token = request.cookies.get(COOKIE_NAME)
    user = resolve_session(db, token, datetime.now(UTC)) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="not_authenticated")
    return user


def public() -> None:
    """Marks a route as open to everyone."""
