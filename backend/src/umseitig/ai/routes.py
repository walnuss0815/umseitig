import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai import client, readers_config, schedule, status, vision
from umseitig.ai import settings as ai_settings
from umseitig.ai.readers_config import CONFIG_SLOT
from umseitig.auth.deps import Role, require_role
from umseitig.config import Settings
from umseitig.db import DbSession
from umseitig.export import secrets
from umseitig.library.photos import refuse
from umseitig.models import AiReader, Album, AlbumPhoto, AppSetting, PhotoSide, User

router = APIRouter(prefix="/api/v1/ai")

Admin = Annotated[User, Depends(require_role(Role.admin))]
Editor = Annotated[User, Depends(require_role(Role.editor))]
Slot = Literal["reader_1", "reader_2"]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


class ReaderOut(BaseModel):
    slot: Slot
    configured: bool
    url: str
    model: str
    has_key: bool
    enabled: bool
    external: bool
    external_confirmed: bool
    from_config: bool
    vision_ok: bool
    # what the server offers; empty when it cannot be reached
    models: list[str] | None
    cloud_models: list[str]


class ReaderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = None
    model: str | None = None
    # write-only: empty removes the key, absent keeps it
    api_key: str | None = None
    enabled: bool | None = None
    external_confirmed: bool | None = None


def _out(slot: Slot, reader: AiReader | None, settings: Settings, *, ask: bool) -> ReaderOut:
    if reader is None:
        return ReaderOut(
            slot=slot,
            configured=False,
            url="",
            model="",
            has_key=False,
            enabled=False,
            external=False,
            external_confirmed=False,
            from_config=False,
            vision_ok=False,
            models=None,
            cloud_models=[],
        )
    offered: list[dict[str, Any]] | None = None
    if ask:
        try:
            offered = client.models(
                reader.url,
                readers_config.api_key(settings, reader),
                timeout=3,
                connect=client.STATUS_CONNECT_TIMEOUT,
            )
        except client.Unreachable:
            pass
    return ReaderOut(
        slot=slot,
        configured=True,
        url=reader.url,
        model=reader.model,
        has_key=reader.secret is not None
        or (reader.from_config and readers_config.api_key(settings, reader) is not None),
        enabled=reader.enabled,
        external=readers_config.is_external(reader.url),
        external_confirmed=reader.external_confirmed,
        from_config=reader.from_config,
        vision_ok=reader.vision_ok_at is not None,
        models=None if offered is None else [m["id"] for m in offered],
        cloud_models=[] if offered is None else readers_config.cloud_models(offered),
    )


@router.get("/readers/{slot}")
def read_reader(slot: Slot, _: Admin, db: DbSession, request: Request) -> ReaderOut:
    settings = _settings(request)
    return _out(slot, readers_config.load(db, settings, slot), settings, ask=True)


@router.put("/readers/{slot}")
def save_reader(slot: Slot, body: ReaderIn, _: Admin, db: DbSession, request: Request) -> ReaderOut:
    settings = _settings(request)
    reader = readers_config.load(db, settings, slot)
    url = body.url if body.url is not None else reader.url if reader else None
    model = body.model if body.model is not None else reader.model if reader else None
    if not url or not model:
        raise refuse(422, "url_and_model_required")
    url = url.strip().rstrip("/")
    if _origin(url) is None:
        raise refuse(422, "invalid_url")
    # a confirmation holds only for the server it was given for, like a stored key
    kept = bool(reader and reader.external_confirmed and _origin(reader.url) == _origin(url))
    confirmed = body.external_confirmed if body.external_confirmed is not None else kept
    if readers_config.is_external(url) and not confirmed:
        raise refuse(422, "external_confirmation_required")
    key = _new_key(settings, reader, body, url)
    offered = _offered(url, key)
    ids = [m["id"] for m in offered]
    if model not in ids:
        raise refuse(422, "model_not_offered", models=ids)
    changed = (
        reader is None
        or (reader.url, reader.model) != (url, model)
        or key != (readers_config.api_key(settings, reader))
    )
    vision_ok_at = None if changed else reader.vision_ok_at if reader else None
    enabled = body.enabled if body.enabled is not None else bool(reader and reader.enabled)
    if enabled and vision_ok_at is None:
        raise refuse(409, "vision_check_required")
    stored = db.scalar(select(AiReader).where(AiReader.slot == slot))
    reads_again = enabled and (stored is None or not stored.enabled or stored.model != model)
    if stored is None:
        stored = AiReader(slot=slot, failures=0)
        db.add(stored)
    stored.url, stored.model, stored.enabled = url, model, enabled
    stored.external_confirmed = confirmed
    stored.secret = secrets.encrypt(settings, key) if key else None
    stored.vision_ok_at = vision_ok_at
    stored.from_config = False
    db.flush()
    if reads_again:
        schedule.schedule_all(db, slot, model)
    return _out(slot, stored, settings, ask=False).model_copy(
        update={"models": ids, "cloud_models": readers_config.cloud_models(offered)}
    )


def _origin(url: str) -> tuple[str, str, int] | None:
    """Scheme, host and port of a plain http(s) address; None for anything else, such as an
    address with a password, a query or a fragment."""
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None
    plain = parts.hostname and parts.username is None and parts.password is None
    if parts.scheme not in ("http", "https") or not plain or parts.query or parts.fragment:
        return None
    return parts.scheme, str(parts.hostname).lower(), port


def _new_key(settings: Settings, reader: AiReader | None, body: ReaderIn, url: str) -> str | None:
    """The key to keep: one sent now, else the stored one, but only for the server it was for."""
    if body.api_key is not None:
        return body.api_key or None
    if reader is None or _origin(reader.url) != _origin(url):
        return None
    return readers_config.api_key(settings, reader)


def _offered(url: str, key: str | None) -> list[dict[str, Any]]:
    try:
        return client.models(url, key)
    except client.Unreachable as error:
        raise refuse(502, "server_unreachable", message=str(error)) from error


@router.post("/readers/{slot}/vision-check")
def vision_check(slot: Slot, _: Admin, db: DbSession, request: Request) -> dict[str, Any]:
    """Shows the reader a typed word. Only a reader that reads it is allowed to be enabled.

    The connection goes back to the pool while the model thinks, and the result is kept only if
    the reader still has the address, model and key it was checked with.
    """
    settings = _settings(request)
    reader = readers_config.load(db, settings, slot)
    if reader is None:
        raise refuse(404, "not_found")
    checked = (reader.url, reader.model, reader.secret)
    key = readers_config.api_key(settings, reader)
    # commit, not roll back: the login renewal of this request goes with it. The reader is
    # expired now, so use the copies; reading it would start a transaction
    db.commit()
    word = vision.new_word()
    try:
        answer = client.say(checked[0], key, checked[1], vision.image_of(word), vision.QUESTION)
    except client.Unreachable as error:
        raise refuse(502, "server_unreachable", message=str(error)) from error
    ok = vision.passed(word, answer)
    current = db.scalar(select(AiReader).where(AiReader.slot == slot))
    if current is None and slot == CONFIG_SLOT:  # the reader from the configuration, not stored yet
        current = readers_config.config_reader(settings)
        if current is not None and (current.url, current.model, current.secret) == checked:
            db.add(current)
    stored = current is not None and (current.url, current.model, current.secret) == checked
    if stored and current is not None:
        current.vision_ok_at = datetime.now(UTC) if ok else None
    return {"ok": ok, "answer": answer[:200], "stored": stored}


@router.get("/status")
def read_status(user: Editor, db: DbSession, request: Request) -> dict[str, Any]:
    """The state of the readers. Server error texts and retry times are for admins only."""
    settings = _settings(request)
    now = datetime.now(UTC)
    slots: tuple[Slot, ...] = ("reader_1", "reader_2")
    readers = [
        status.reader_status(slot, readers_config.load(db, settings, slot), settings, now)
        for slot in slots
    ]
    if user.role != Role.admin:
        readers = [
            {k: v for k, v in reader.items() if k not in ("last_error", "next_try_at")}
            for reader in readers
        ]
    return {"readers": readers, "queue": status.queue_counts(db)}


class SettingsOut(BaseModel):
    auto_save_dates: bool
    image_long_edge: int


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_save_dates: StrictBool | None = None
    image_long_edge: Annotated[int, Field(ge=256, le=8192)] | None = None


def _settings_out(db: Session) -> SettingsOut:
    return SettingsOut(
        auto_save_dates=ai_settings.auto_save_dates(db),
        image_long_edge=ai_settings.image_long_edge(db),
    )


@router.get("/settings")
def read_settings(_: Admin, db: DbSession) -> SettingsOut:
    return _settings_out(db)


@router.put("/settings")
def save_settings(body: SettingsIn, user: Admin, db: DbSession) -> SettingsOut:
    """Dates are saved without review only while `auto_save_dates` is on, and need two readers."""
    for key, value in (
        (ai_settings.AUTO_SAVE_DATES_KEY, body.auto_save_dates),
        (ai_settings.IMAGE_LONG_EDGE_KEY, body.image_long_edge),
    ):
        if value is not None:
            db.merge(AppSetting(key=key, value=value, updated_by=user.id))
    db.flush()
    return _settings_out(db)


class AnalyseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    photo_ids: list[uuid.UUID] | None = None
    album_id: uuid.UUID | None = None
    all: bool = False


@router.post("/analyse")
def analyse(body: AnalyseIn, _: Editor, db: DbSession, request: Request) -> dict[str, int]:
    """Queues the readings and the rotation checks again, also of what was read before.

    Only readings are counted. Values a person confirmed do not change: what an analysis finds
    comes as a suggestion.
    """
    if sum([body.photo_ids is not None, body.album_id is not None, body.all]) != 1:
        raise refuse(422, "one_target_required")
    if body.photo_ids is not None:
        ids = _sides(db, PhotoSide.photo_id.in_(body.photo_ids))
    elif body.album_id is not None:
        album = db.get(Album, body.album_id)
        if album is None:
            raise refuse(404, "not_found")
        in_album = select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album.id)
        ids = _sides(db, PhotoSide.photo_id.in_(in_album))
        if album.envelope_side_id is not None:
            ids.append(album.envelope_side_id)
    else:
        ids = _sides(db, PhotoSide.kind.in_(("front", "back", "envelope")))
    model = _settings(request).orientation_model
    for start in range(0, len(ids), schedule.CHUNK):
        sides = db.scalars(
            select(PhotoSide).where(
                PhotoSide.id.in_(ids[start : start + schedule.CHUNK]),
                PhotoSide.kind.in_(schedule.SIDE_KINDS),
            )
        )
        for side in sides:
            schedule.enqueue_orientation(db, side, model, again=True)
    return {"queued": schedule.enqueue_readings(db, ids, again=True)}


def _sides(db: Session, where: Any) -> list[uuid.UUID]:
    return list(db.scalars(select(PhotoSide.id).where(where)))
