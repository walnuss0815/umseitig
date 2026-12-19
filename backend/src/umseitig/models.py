import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from umseitig.db import Base


class UTCDateTime(TypeDecorator[datetime]):
    """SQLite drops the time zone; hand back aware UTC datetimes on every database."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


def now() -> datetime:
    return datetime.now(UTC)


def id_column() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid7)


class User(Base):
    __tablename__ = "user"
    __table_args__ = (
        UniqueConstraint("oidc_issuer", "oidc_subject", name="uq_user_oidc"),
        CheckConstraint("role IN ('admin','editor','viewer')", name="ck_user_role"),
        CheckConstraint("language IN ('de','en')", name="ck_user_language"),
    )

    id: Mapped[uuid.UUID] = id_column()
    username: Mapped[str] = mapped_column(String, unique=True)
    display_name: Mapped[str] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    password_hash: Mapped[str | None] = mapped_column(String)
    oidc_issuer: Mapped[str | None] = mapped_column(String)
    oidc_subject: Mapped[str | None] = mapped_column(String)
    role: Mapped[str] = mapped_column(String)
    language: Mapped[str] = mapped_column(String)
    disabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class LoginSession(Base):
    __tablename__ = "login_session"

    id: Mapped[uuid.UUID] = id_column()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String, unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_used_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Job(Base):
    __tablename__ = "job"
    __table_args__ = (
        CheckConstraint("state IN ('queued','running','done','failed')", name="ck_job_state"),
        Index("ix_job_queue", "state", "priority", "run_after"),
        Index("ix_job_dedupe_key", "dedupe_key"),
        Index(
            "uq_job_dedupe_open",
            "dedupe_key",
            unique=True,
            sqlite_where=text("state IN ('queued','running')"),
            postgresql_where=text("state IN ('queued','running')"),
        ),
    )

    id: Mapped[uuid.UUID] = id_column()
    type: Mapped[str] = mapped_column(String)
    payload: Mapped[Any] = mapped_column(JSON, default=dict)
    dedupe_key: Mapped[str | None] = mapped_column(String)
    state: Mapped[str] = mapped_column(String, default="queued")
    priority: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    worker: Mapped[str | None] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class WorkerLock(Base):
    __tablename__ = "worker_lock"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    holder: Mapped[str] = mapped_column(String)
    lease_until: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class AppSetting(Base):
    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


def enum_check(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    quoted = ",".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({quoted})", name=name)


class Album(Base):
    __tablename__ = "album"

    id: Mapped[uuid.UUID] = id_column()
    name: Mapped[str] = mapped_column(String)
    envelope_side_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("photo_side.id", use_alter=True, name="fk_album_envelope_side_id")
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class Photo(Base):
    __tablename__ = "photo"

    id: Mapped[uuid.UUID] = id_column()
    origin_album_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("album.id"))
    scanned_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    visible: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class AlbumPhoto(Base):
    __tablename__ = "album_photo"

    album_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("album.id"), primary_key=True)
    photo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("photo.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ImportSession(Base):
    __tablename__ = "import_session"
    __table_args__ = (
        enum_check("kind", ("folder", "upload"), "ck_import_session_kind"),
        enum_check(
            "pairing_mode",
            ("two_page", "scan_order", "fronts_only"),
            "ck_import_session_pairing_mode",
        ),
        enum_check(
            "state", ("active", "stopping", "checking", "closed"), "ck_import_session_state"
        ),
        Index(
            "one_open_session",
            "user_id",
            unique=True,
            sqlite_where=text("state IN ('active','stopping') AND kind = 'folder'"),
            postgresql_where=text("state IN ('active','stopping') AND kind = 'folder'"),
        ),
    )

    id: Mapped[uuid.UUID] = id_column()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user.id"))
    album_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("album.id"))
    kind: Mapped[str] = mapped_column(String)
    pairing_mode: Mapped[str] = mapped_column(String)
    expects_envelope: Mapped[bool] = mapped_column(Boolean)
    state: Mapped[str] = mapped_column(String, default="active")
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    stopped_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_file_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class ImportLoad(Base):
    __tablename__ = "import_load"

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("import_session.id"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class SourceFile(Base):
    __tablename__ = "source_file"
    __table_args__ = (
        enum_check("channel", ("folder", "upload"), "ck_source_file_channel"),
        enum_check("state", ("seen", "ready", "imported", "failed"), "ck_source_file_state"),
        Index("ix_source_file_state", "state"),
        Index("ix_source_file_session_id", "session_id"),
        Index("ix_source_file_sha256", "sha256"),
        Index("ix_source_file_source_path", "source_path"),
        Index(
            "one_open_row_per_path",
            "source_path",
            unique=True,
            sqlite_where=text("state IN ('seen','ready')"),
            postgresql_where=text("state IN ('seen','ready')"),
        ),
    )

    id: Mapped[uuid.UUID] = id_column()
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("import_session.id"))
    imported_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    channel: Mapped[str] = mapped_column(String)
    original_name: Mapped[str] = mapped_column(String(255))
    source_path: Mapped[str | None] = mapped_column(String)
    source_size: Mapped[int | None] = mapped_column(BigInteger)
    source_mtime: Mapped[float | None] = mapped_column(Float)
    source_removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    last_change_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    stable_passes: Mapped[int] = mapped_column(Integer, default=0)
    load_number: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String)
    stored_relpath: Mapped[str | None] = mapped_column(String)
    media_type: Mapped[str | None] = mapped_column(String)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    page_count: Mapped[int | None] = mapped_column(Integer)
    added_back: Mapped[bool] = mapped_column(Boolean, default=False)
    state: Mapped[str] = mapped_column(String, default="seen")
    error: Mapped[str | None] = mapped_column(String)
    error_code: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class PhotoSide(Base):
    __tablename__ = "photo_side"
    __table_args__ = (
        enum_check("kind", ("pending", "front", "back", "envelope"), "ck_photo_side_kind"),
        CheckConstraint("rotation IN (0,90,180,270)", name="ck_photo_side_rotation"),
        enum_check(
            "crop_origin", ("none", "auto", "unsure", "manual"), "ck_photo_side_crop_origin"
        ),
        CheckConstraint("kind <> 'front' OR photo_id IS NOT NULL", name="ck_photo_side_front"),
        CheckConstraint(
            "kind NOT IN ('envelope','pending') OR photo_id IS NULL", name="ck_photo_side_loose"
        ),
        UniqueConstraint("source_file_id", "page_index", name="uq_photo_side_page"),
        Index(
            "one_side_per_photo",
            "photo_id",
            "kind",
            unique=True,
            sqlite_where=text("photo_id IS NOT NULL"),
            postgresql_where=text("photo_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = id_column()
    source_file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_file.id"))
    page_index: Mapped[int] = mapped_column(Integer)
    photo_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo.id"))
    kind: Mapped[str] = mapped_column(String)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    dpi: Mapped[int | None] = mapped_column(Integer)
    is_blank: Mapped[bool | None] = mapped_column(Boolean)
    looks_like_photo: Mapped[bool | None] = mapped_column(Boolean)
    rotation: Mapped[int] = mapped_column(Integer, default=0)
    crop: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    crop_origin: Mapped[str] = mapped_column(String, default="none")
    edit_version: Mapped[int] = mapped_column(Integer, default=0)
    position: Mapped[int | None] = mapped_column(Integer)
    discarded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    discarded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)
