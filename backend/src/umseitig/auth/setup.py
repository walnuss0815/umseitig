from sqlalchemy import select, text
from sqlalchemy.orm import Session

from umseitig.auth.passwords import hash_password
from umseitig.models import User


def users_exist(db: Session) -> bool:
    return db.scalars(select(User.id).limit(1)).first() is not None


def create_first_admin(
    db: Session, username: str, display_name: str, password: str, language: str
) -> User | None:
    """Returns None if another user exists; the caller then has to roll back."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7355608)"))
    if users_exist(db):
        return None
    user = User(
        username=username,
        display_name=display_name,
        password_hash=hash_password(password),
        role="admin",
        language=language,
    )
    db.add(user)
    db.flush()
    # SQLite only takes its write lock at the flush, so a concurrent first setup is caught here
    if len(db.scalars(select(User.id).limit(2)).all()) > 1:
        return None
    return user
