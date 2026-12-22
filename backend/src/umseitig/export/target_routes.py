import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, Depends, Request
from pydantic import (
    BaseModel,
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, at_least, require_role
from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.export import secrets
from umseitig.export.names import DEFAULT_PATTERN, check_pattern, sanitize
from umseitig.export.secrets import SecretUnreadable
from umseitig.export.targets import open_target
from umseitig.export.targets.base import (
    DEFAULT_PARALLEL_EXPORTS,
    MAX_PARALLEL_EXPORTS,
    CheckResult,
    TargetUnreachable,
)
from umseitig.library.photos import refuse
from umseitig.library.schemas import Strict
from umseitig.models import ExportRun, ExportTarget, User

router = APIRouter(prefix="/api/v1/targets")

Editor = Annotated[User, Depends(require_role(Role.editor))]
Admin = Annotated[User, Depends(require_role(Role.admin))]
TargetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class FolderSettings(Strict):
    subfolder: str = Field("", max_length=200)
    pattern: str = Field(DEFAULT_PATTERN, max_length=100)
    parallel_exports: int = Field(DEFAULT_PARALLEL_EXPORTS, ge=1, le=MAX_PARALLEL_EXPORTS)

    @field_validator("subfolder")
    @classmethod
    def _relative(cls, value: str) -> str:
        parts = value.replace("\\", "/").split("/")
        if value.startswith(("/", "\\")) or ".." in parts:
            raise ValueError("subfolder must be relative and without ..")
        return "/".join(sanitize(p) for p in parts if p not in ("", "."))

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, value: str) -> str:
        check_pattern(value)
        return value


class ImmichSettings(Strict):
    url: str = Field(max_length=500, pattern=r"^https?://\S+$")
    parallel_exports: int = Field(DEFAULT_PARALLEL_EXPORTS, ge=1, le=MAX_PARALLEL_EXPORTS)


SETTINGS: dict[str, type[Strict]] = {"folder": FolderSettings, "immich": ImmichSettings}


class TargetIn(Strict):
    name: TargetName
    type: Literal["folder", "immich"]
    settings: dict[str, Any] = {}
    api_key: SecretStr | None = Field(None, min_length=1, max_length=500)
    enabled: bool = True

    @model_validator(mode="after")
    def _key_only_for_immich(self) -> Self:
        if self.type == "folder" and self.api_key is not None:
            raise ValueError("a folder target has no key")
        return self


class TargetPatch(Strict):
    name: TargetName | None = None
    settings: dict[str, Any] | None = None
    api_key: SecretStr | None = Field(None, min_length=1, max_length=500)
    enabled: bool | None = None


class TargetOut(BaseModel):
    id: uuid.UUID
    name: str
    type: str
    enabled: bool
    settings: dict[str, Any] | None
    has_key: bool
    created_at: datetime


def _out(target: ExportTarget, *, full: bool = True) -> TargetOut:
    return TargetOut(
        id=target.id,
        name=target.name,
        type=target.type,
        enabled=target.enabled,
        settings=target.settings if full else None,
        has_key=target.secret is not None,
        created_at=target.created_at,
    )


def _settings(type: str, raw: dict[str, Any]) -> dict[str, Any]:
    try:
        return SETTINGS[type].model_validate(raw).model_dump()
    except ValidationError as error:
        # the fields only: the input may hold what must not be echoed
        fields = sorted({".".join(map(str, e["loc"])) for e in error.errors()})
        raise refuse(422, "invalid_settings", fields=fields) from None


def _target(db: Session, target_id: uuid.UUID) -> ExportTarget:
    target = db.get(ExportTarget, target_id)
    if target is None:
        raise refuse(404, "not_found")
    return target


def _name_free(db: Session, name: str, own: uuid.UUID | None = None) -> None:
    taken = db.scalar(select(ExportTarget.id).where(func.lower(ExportTarget.name) == name.lower()))
    if taken is not None and taken != own:
        raise refuse(409, "name_taken")


@router.get("")
def list_targets(user: Editor, db: DbSession) -> list[TargetOut]:
    """Admins see every target; editors only the enabled ones, to choose from, without settings."""
    admin = at_least(Role(user.role), Role.admin)
    query = select(ExportTarget).order_by(func.lower(ExportTarget.name), ExportTarget.id)
    if not admin:
        query = query.where(ExportTarget.enabled.is_(True))
    return [_out(t, full=admin) for t in db.scalars(query)]


@router.post("", status_code=201)
def create_target(body: TargetIn, _: Admin, db: DbSession, request: Request) -> TargetOut:
    settings: Settings = request.app.state.settings
    if body.type == "immich" and body.api_key is None:
        raise refuse(422, "api_key_required")
    _name_free(db, body.name)
    target = ExportTarget(
        name=body.name,
        type=body.type,
        settings=_settings(body.type, body.settings),
        secret=secrets.encrypt(settings, body.api_key.get_secret_value()) if body.api_key else None,
        enabled=body.enabled,
    )
    db.add(target)
    _flush_unique(db)
    return _out(target)


def _flush_unique(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError:  # two creates of one name at once
        db.rollback()
        raise refuse(409, "name_taken") from None


@router.get("/{target_id}")
def get_target(target_id: uuid.UUID, _: Admin, db: DbSession) -> TargetOut:
    return _out(_target(db, target_id))


@router.patch("/{target_id}")
def patch_target(
    target_id: uuid.UUID, body: TargetPatch, _: Admin, db: DbSession, request: Request
) -> TargetOut:
    target = _target(db, target_id)
    if body.name is not None:
        _name_free(db, body.name, target.id)
        target.name = body.name
    if body.settings is not None:
        target.settings = _settings(target.type, body.settings)
    if body.api_key is not None:
        if target.type == "folder":
            raise refuse(422, "no_key_for_folder")
        target.secret = secrets.encrypt(request.app.state.settings, body.api_key.get_secret_value())
    if body.enabled is not None:
        target.enabled = body.enabled
    _flush_unique(db)
    return _out(target)


@router.post("/{target_id}/check")
def check_target(target_id: uuid.UUID, _: Admin, db: DbSession, request: Request) -> CheckResult:
    """Tries the target without sending anything; the reason of a failure is a code, not a 4xx."""
    target = _target(db, target_id)
    try:
        client = open_target(request.app.state.settings, target)
        try:
            return client.test()
        finally:
            client.close()
    except SecretUnreadable:
        return CheckResult(ok=False, error="target_key_unreadable")
    except TargetUnreachable as error:  # the target could not even be opened
        return CheckResult(ok=False, error=error.code)


@router.delete("/{target_id}", status_code=204)
def delete_target(target_id: uuid.UUID, _: Admin, db: DbSession) -> None:
    target = _target(db, target_id)
    if db.scalar(select(ExportRun.id).where(ExportRun.target_id == target.id).limit(1)):
        raise refuse(409, "target_in_use")
    try:
        db.delete(target)
        db.flush()
    except IntegrityError:  # a run was created meanwhile
        db.rollback()
        raise refuse(409, "target_in_use") from None
