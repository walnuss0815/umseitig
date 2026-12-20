import logging
import uuid
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from starlette.responses import RedirectResponse

from umseitig.auth.deps import Role, public, require_role
from umseitig.auth.local_login import is_oidc_user, local_login_enabled, set_local_login
from umseitig.auth.oidc import STATE_COOKIE, STATE_PATH, STATE_SECONDS, OidcClient, OidcError
from umseitig.auth.oidc_users import KEPT_ADMIN_KEY, sign_in_user
from umseitig.auth.sessions import create_session, set_cookie
from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.models import AppSetting, User

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")

Admin = Annotated[User, Depends(require_role(Role.admin))]
REDIRECT: dict[int | str, dict[str, Any]] = {303: {"description": "Redirect"}}


class AuthConfig(BaseModel):
    oidc_enabled: bool
    button_label: str
    local_login: bool


class AuthWarning(BaseModel):
    code: str
    user: str


class AuthSettings(BaseModel):
    local_login: bool
    oidc_enabled: bool
    issuer: str
    can_disable: bool
    warnings: list[AuthWarning]


class AuthSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local_login: bool


def _oidc(request: Request) -> OidcClient:
    oidc: OidcClient | None = request.app.state.oidc
    if oidc is None:
        raise HTTPException(status_code=404, detail="oidc_disabled")
    return oidc


def _refused(code: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?{urlencode({'oidc_error': code})}", status_code=303)
    response.delete_cookie(STATE_COOKIE, path=STATE_PATH, httponly=True, samesite="lax")
    return response


def _keys(request: Request) -> list[str]:
    return [f"oidc:{request.client.host if request.client else 'unknown'}"]


@router.get("/auth/oidc/start", dependencies=[Depends(public)], responses=REDIRECT)
def oidc_start(request: Request, return_to: str | None = None) -> RedirectResponse:
    oidc = _oidc(request)
    limiter = request.app.state.login_limiter
    if limiter.retry_after(_keys(request)) is not None:
        return _refused("rate_limited")
    try:
        url, cookie = oidc.start(return_to)
    except OidcError as error:
        log.warning("OIDC start failed: %s", error.code)
        return _refused(error.code)
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        STATE_COOKIE,
        cookie,
        max_age=STATE_SECONDS,
        path=STATE_PATH,
        httponly=True,
        samesite="lax",
        secure=request.app.state.settings.secure_cookies,
    )
    return response


@router.get("/auth/oidc/callback", dependencies=[Depends(public)], responses=REDIRECT)
def oidc_callback(
    request: Request,
    db: DbSession,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    oidc = _oidc(request)
    settings: Settings = request.app.state.settings
    limiter = request.app.state.login_limiter
    if limiter.retry_after(_keys(request)) is not None:
        return _refused("rate_limited")
    try:
        if error:
            raise OidcError("provider_error")
        if not code or not state:
            raise OidcError("invalid_state")
        identity = oidc.finish(code, state, request.cookies.get(STATE_COOKIE))
        token = create_session(db, sign_in_user(db, settings, identity))
    except OidcError as failure:
        log.warning("OIDC sign-in refused: %s", failure.code)
        limiter.failed(_keys(request))
        return _refused(failure.code)
    limiter.succeeded(_keys(request))
    response = RedirectResponse(identity.return_to, status_code=303)
    set_cookie(response, token, settings)
    response.delete_cookie(STATE_COOKIE, path=STATE_PATH, httponly=True, samesite="lax")
    return response


@router.get("/auth/config", dependencies=[Depends(public)])
def auth_config(request: Request, db: DbSession) -> AuthConfig:
    settings: Settings = request.app.state.settings
    return AuthConfig(
        oidc_enabled=settings.oidc_enabled,
        button_label=settings.oidc_button_label,
        local_login=local_login_enabled(db, settings),
    )


def _warnings(db: DbSession) -> list[AuthWarning]:
    row = db.get(AppSetting, KEPT_ADMIN_KEY, populate_existing=True)
    kept = (
        db.get(User, uuid.UUID(row.value))
        if row is not None and isinstance(row.value, str)
        else None
    )
    # a kept admin who is none any more is a solved problem, whatever the flag still says
    if kept is None or kept.role != Role.admin or kept.disabled_at is not None:
        return []
    return [AuthWarning(code="last_admin_kept", user=kept.display_name)]


def _current(db: DbSession, settings: Settings, user: User) -> AuthSettings:
    return AuthSettings(
        local_login=local_login_enabled(db, settings),
        oidc_enabled=settings.oidc_enabled,
        issuer=settings.oidc_issuer if settings.oidc_enabled else "",
        can_disable=is_oidc_user(user, settings),
        warnings=_warnings(db),
    )


@router.get("/settings/auth")
def get_auth_settings(request: Request, user: Admin, db: DbSession) -> AuthSettings:
    return _current(db, request.app.state.settings, user)


@router.put("/settings/auth")
def put_auth_settings(
    body: AuthSettingsIn, request: Request, user: Admin, db: DbSession
) -> AuthSettings:
    settings: Settings = request.app.state.settings
    if not body.local_login:
        if not settings.oidc_enabled:
            raise HTTPException(status_code=409, detail="oidc_not_enabled")
        # An OIDC user has no password, so only an OIDC sign-in gets them a session. Being an
        # active admin of the configured provider is then also the "one OIDC admin exists" rule.
        if not is_oidc_user(user, settings):
            raise HTTPException(status_code=409, detail="not_oidc_session")
    set_local_login(db, body.local_login, user.id)
    db.flush()
    return _current(db, settings, user)


@router.delete("/settings/auth/warnings/last_admin_kept", status_code=204)
def dismiss_last_admin_kept(user: Admin, db: DbSession) -> None:
    row = db.get(AppSetting, KEPT_ADMIN_KEY)
    if row is not None:
        db.delete(row)
