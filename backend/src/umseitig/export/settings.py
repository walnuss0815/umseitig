import re
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library.photos import refuse
from umseitig.models import AppSetting, User

router = APIRouter(prefix="/api/v1/settings/export")

Admin = Annotated[User, Depends(require_role(Role.admin))]
Language = Literal["de", "en"]

LANGUAGE_KEY = "content_language"
TEMPLATE_KEY = "export.template"
PLACEHOLDERS = ("own_description", "back_text", "names", "caption", "date_note")
DEFAULT_TEMPLATE = "\n".join(f"{{{name}}}" for name in PLACEHOLDERS)
MAX_TEMPLATE = 2000


def unknown_placeholders(template: str) -> list[str]:
    found = set(re.findall(r"\{([^{}]*)\}", template))
    return sorted(found - set(PLACEHOLDERS))


def _get(db: Session, key: str, default: str) -> str:
    row = db.get(AppSetting, key)
    return default if row is None else str(row.value)


def _set(db: Session, key: str, value: str, user_id: uuid.UUID | None) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value, updated_by=user_id))
    else:
        row.value, row.updated_by = value, user_id


def get_content_language(db: Session) -> Language:
    return "en" if _get(db, LANGUAGE_KEY, "de") == "en" else "de"


def set_content_language(db: Session, value: Language, user_id: uuid.UUID | None) -> None:
    _set(db, LANGUAGE_KEY, value, user_id)


def get_template(db: Session) -> str:
    return _get(db, TEMPLATE_KEY, DEFAULT_TEMPLATE)


def set_template(db: Session, value: str, user_id: uuid.UUID | None) -> None:
    _set(db, TEMPLATE_KEY, value, user_id)


class ExportSettings(BaseModel):
    content_language: Language
    template: str


class ExportSettingsIn(BaseModel):
    content_language: Language | None = None
    template: str | None = Field(None, max_length=MAX_TEMPLATE)


def _current(db: Session) -> ExportSettings:
    return ExportSettings(content_language=get_content_language(db), template=get_template(db))


@router.get("")
def read(_: Admin, db: DbSession) -> ExportSettings:
    return _current(db)


@router.put("")
def update(body: ExportSettingsIn, user: Admin, db: DbSession) -> ExportSettings:
    if body.template is not None:
        if unknown := unknown_placeholders(body.template):
            raise refuse(422, "unknown_placeholder", placeholders=unknown)
        set_template(db, body.template, user.id)
    if body.content_language is not None:
        set_content_language(db, body.content_language, user.id)
    db.flush()
    return _current(db)
