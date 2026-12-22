from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library.photos import refuse
from umseitig.models import User
from umseitig.settings_store import get_setting, set_setting

router = APIRouter(prefix="/api/v1/settings/map")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Admin = Annotated[User, Depends(require_role(Role.admin))]

ENABLED_KEY = "map.enabled"
LIGHT_KEY = "map.light_style"
DARK_KEY = "map.dark_style"
LIGHT_DEFAULT = "https://tiles.openfreemap.org/styles/liberty"
DARK_DEFAULT = "https://tiles.openfreemap.org/styles/dark"
MAX_URL = 2000


class MapSettings(BaseModel):
    enabled: bool
    light_style: str
    dark_style: str


class MapSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    light_style: str | None = Field(None, max_length=MAX_URL)
    dark_style: str | None = Field(None, max_length=MAX_URL)


def _current(db: Session) -> MapSettings:
    return MapSettings(
        enabled=bool(get_setting(db, ENABLED_KEY, True)),
        light_style=str(get_setting(db, LIGHT_KEY, LIGHT_DEFAULT)),
        dark_style=str(get_setting(db, DARK_KEY, DARK_DEFAULT)),
    )


def _is_https(url: str) -> bool:
    # what is checked is what is stored, so no whitespace or control character anywhere
    if any(c.isspace() or not c.isprintable() for c in url):
        return False
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018  # a bad port raises here
    except ValueError:
        return False
    # userinfo would be shown to every viewer
    return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc


@router.get("")
def read(_: Viewer, db: DbSession) -> MapSettings:
    return _current(db)


@router.put("")
def update(body: MapSettingsIn, user: Admin, db: DbSession) -> MapSettings:
    styles = {LIGHT_KEY: body.light_style, DARK_KEY: body.dark_style}
    if any(url is not None and not _is_https(url) for url in styles.values()):
        raise refuse(422, "style_url_not_https")
    if body.enabled is not None:
        set_setting(db, ENABLED_KEY, body.enabled, user.id)
    for key, url in styles.items():
        if url is not None:
            set_setting(db, key, url, user.id)
    db.flush()
    return _current(db)
