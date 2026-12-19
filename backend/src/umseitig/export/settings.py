import re
import uuid
from collections.abc import Mapping
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library.photos import refuse
from umseitig.models import AppSetting, User, now

router = APIRouter(prefix="/api/v1/settings/export")

Admin = Annotated[User, Depends(require_role(Role.admin))]
Language = Literal["de", "en"]

LANGUAGE_KEY = "content_language"
TEMPLATE_KEY = "export.template"
PLACEHOLDERS = ("own_description", "back_text", "names", "caption", "date_note")
DEFAULT_TEMPLATE = "\n".join(f"{{{name}}}" for name in PLACEHOLDERS)
MAX_TEMPLATE = 2000
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


def unknown_placeholders(template: str) -> list[str]:
    return sorted(set(PLACEHOLDER.findall(template)) - set(PLACEHOLDERS))


def render_template(template: str, values: Mapping[str, str]) -> str:
    """Replaces whole `{name}` placeholders; anything else, lone braces included, stays as is."""
    return PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), template)


def _get(db: Session, key: str, default: str) -> str:
    row = db.get(AppSetting, key, populate_existing=True)
    return default if row is None else str(row.value)


def _set(db: Session, key: str, value: str, user_id: uuid.UUID | None) -> None:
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
    model_config = ConfigDict(extra="forbid")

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
