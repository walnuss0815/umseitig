import uuid

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.models import User
from umseitig.settings_store import get_setting, set_setting

KEY = "auth.local_login"


def local_login_enabled(db: Session, settings: Settings) -> bool:
    """The switch only counts while OIDC is configured, so removing OIDC never locks anyone out."""
    if not settings.oidc_enabled:
        return True
    return bool(get_setting(db, KEY, True))


def set_local_login(db: Session, value: bool, user_id: uuid.UUID | None) -> None:
    set_setting(db, KEY, value, user_id)


def is_oidc_user(user: User, settings: Settings) -> bool:
    """A user of the configured provider without a password, so every session is an OIDC one."""
    return (
        settings.oidc_enabled
        and user.password_hash is None
        and user.oidc_subject is not None
        and user.oidc_issuer == settings.oidc_issuer
    )


def require_local_login(request: Request, db: DbSession) -> None:
    if not local_login_enabled(db, request.app.state.settings):
        raise HTTPException(status_code=403, detail="local_login_disabled")
