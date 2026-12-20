import uuid

from fastapi import HTTPException, Request
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.models import AppSetting, User, now

KEY = "auth.local_login"


def local_login_enabled(db: Session, settings: Settings) -> bool:
    """The switch only counts while OIDC is configured, so removing OIDC never locks anyone out."""
    if not settings.oidc_enabled:
        return True
    row = db.get(AppSetting, KEY, populate_existing=True)
    return row is None or bool(row.value)


def save_setting(db: Session, key: str, value: object, user_id: uuid.UUID | None) -> None:
    # an upsert: two first saves at once must not fail on the primary key
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert
    stamp = now()
    db.execute(
        insert(AppSetting)
        .values(key=key, value=value, updated_by=user_id, created_at=stamp, updated_at=stamp)
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"value": value, "updated_by": user_id, "updated_at": stamp},
        )
    )


def set_local_login(db: Session, value: bool, user_id: uuid.UUID | None) -> None:
    save_setting(db, KEY, value, user_id)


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
