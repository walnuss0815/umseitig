import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.models import LoginSession, User

COOKIE_NAME = "umseitig_session"
SESSION_DAYS = 30
TOUCH_SECONDS = 60
# The server decides when a session ends and extends it while in use, so the cookie must outlive it.
COOKIE_MAX_AGE = 400 * 24 * 3600


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    db.add(
        LoginSession(
            user_id=user.id,
            token_hash=_hash(token),
            expires_at=now + timedelta(days=SESSION_DAYS),
            last_used_at=now,
        )
    )
    db.flush()
    return token


def resolve_session(db: Session, token: str, now: datetime) -> User | None:
    row = db.scalars(select(LoginSession).where(LoginSession.token_hash == _hash(token))).first()
    if row is None or row.expires_at <= now:
        return None
    user = db.get(User, row.user_id)
    if user is None or user.disabled_at is not None:
        return None
    if now - row.last_used_at > timedelta(seconds=TOUCH_SECONDS):
        row.last_used_at = now
        row.expires_at = now + timedelta(days=SESSION_DAYS)
    return user


def end_session(db: Session, token: str) -> None:
    db.execute(delete(LoginSession).where(LoginSession.token_hash == _hash(token)))


def end_user_sessions(db: Session, user_id: uuid.UUID, except_token: str | None = None) -> None:
    stmt = delete(LoginSession).where(LoginSession.user_id == user_id)
    if except_token is not None:
        stmt = stmt.where(LoginSession.token_hash != _hash(except_token))
    db.execute(stmt)


def delete_expired_sessions(db: Session, now: datetime) -> None:
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now))


def set_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, httponly=True, samesite="lax")
