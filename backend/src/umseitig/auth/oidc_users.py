import hashlib
import logging
import re
import secrets
import unicodedata
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.auth.admins import is_last_admin
from umseitig.auth.deps import Role
from umseitig.auth.local_login import save_setting
from umseitig.auth.oidc import Identity, OidcError
from umseitig.auth.passwords import normalise_username, valid_username
from umseitig.auth.sessions import end_user_sessions
from umseitig.auth.setup import users_exist
from umseitig.config import Settings
from umseitig.imports.watcher import ensure_user_folder
from umseitig.models import AppSetting, User

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
KEPT_ADMIN_KEY = "auth.last_admin_kept"


def role_for(groups: list[str], settings: Settings) -> Role | None:
    """The highest role a group grants; None when none matches. No viewer list: all are viewers."""
    if set(groups) & set(settings.oidc_admin_groups):
        return Role.admin
    if set(groups) & set(settings.oidc_editor_groups):
        return Role.editor
    if not settings.oidc_viewer_groups or set(groups) & set(settings.oidc_viewer_groups):
        return Role.viewer
    return None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _username(db: Session, identity: Identity, settings: Settings) -> str:
    claims = identity.claims
    raw = _text(claims.get("preferred_username")) or _text(claims.get("email")).partition("@")[0]
    name = normalise_username(raw)

    def free(candidate: str) -> bool:
        return db.scalars(select(User.id).where(User.username == candidate)).first() is None

    if valid_username(name) and free(name):
        return name
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^a-z0-9_-]+", "-", ascii_name).strip("-") or "user"
    digest = hashlib.sha256(f"{settings.oidc_issuer}\0{identity.subject}".encode()).hexdigest()
    for width in (6, 12, 24):
        candidate = f"{stem[: 31 - width]}-{digest[:width]}"
        if free(candidate):
            return candidate
    return f"user-{secrets.token_hex(12)}"


def _profile(user: User, claims: dict[str, Any]) -> None:
    name = _text(claims.get("name")) or _text(claims.get("preferred_username"))
    if name.strip():
        user.display_name = name.strip()[:100]
    email = _text(claims.get("email"))
    if email and len(email) <= 254:
        user.email = email


def _keep_admin(db: Session, user: User) -> None:
    log.warning(
        "user %s is the last admin and the groups would take that away; keeping admin", user.id
    )
    save_setting(db, KEPT_ADMIN_KEY, str(user.id), None)


def forget_kept_admin(db: Session, user_id: uuid.UUID) -> None:
    """The warning is about one user; it ends when that user's role is decided normally again."""
    row = db.get(AppSetting, KEPT_ADMIN_KEY, populate_existing=True)
    if row is not None and row.value == str(user_id):
        db.delete(row)


def sign_in_user(db: Session, settings: Settings, identity: Identity) -> User:
    """The user for a verified identity: created or updated from the provider, or refused."""
    role = role_for(identity.groups, settings)
    for _ in range(MAX_ATTEMPTS):
        user = db.scalars(
            select(User).where(
                User.oidc_issuer == settings.oidc_issuer, User.oidc_subject == identity.subject
            )
        ).first()
        if user is not None:
            if user.disabled_at is not None:
                raise OidcError("disabled")
            if role is None:
                if is_last_admin(db, user, settings):
                    _keep_admin(db, user)
                    return user
                end_user_sessions(db, user.id)
                raise OidcError("no_group")
            if role != user.role and user.role == Role.admin and is_last_admin(db, user, settings):
                _keep_admin(db, user)
            else:
                user.role = role
                forget_kept_admin(db, user.id)
            _profile(user, identity.claims)
            return user
        if role is None:
            raise OidcError("no_group")
        if role != Role.admin and not users_exist(db):
            raise OidcError("no_admin_yet")
        locale = _text(identity.claims.get("locale")).lower()
        user = User(
            username=_username(db, identity, settings),
            display_name="",
            oidc_issuer=settings.oidc_issuer,
            oidc_subject=identity.subject,
            role=role,
            language="de" if locale.startswith("de") else "en",
        )
        _profile(user, identity.claims)
        user.display_name = user.display_name or user.username
        try:
            with db.begin_nested():
                db.add(user)
        except IntegrityError:
            # a second sign-in of the same person, or the same username, won the race
            continue
        ensure_user_folder(settings, user.username)
        return user
    raise OidcError("conflict")
