import uuid

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role
from umseitig.auth.local_login import local_login_enabled
from umseitig.config import Settings
from umseitig.models import User


def _active_admins(db: Session, settings: Settings) -> Select[uuid.UUID]:
    """Active admins who can sign in: while local login is off, only those of the OIDC provider."""
    stmt = select(User.id).where(User.role == Role.admin, User.disabled_at.is_(None))
    if not local_login_enabled(db, settings):
        stmt = stmt.where(User.oidc_issuer == settings.oidc_issuer)
    return stmt


def is_last_admin(db: Session, user: User, settings: Settings) -> bool:
    """Whether `user` is the only active admin who can sign in. Locks the admin rows."""
    if user.role != Role.admin or user.disabled_at is not None:
        return False
    # Locking every one of them in id order serialises concurrent demotions on PostgreSQL.
    ids = db.scalars(_active_admins(db, settings).order_by(User.id).with_for_update()).all()
    return not any(i != user.id for i in ids)


def count_admins(db: Session, settings: Settings) -> int:
    subquery = _active_admins(db, settings).subquery()
    return db.scalar(select(func.count()).select_from(subquery)) or 0
