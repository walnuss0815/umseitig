import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column, relationship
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


class CustomPlace(Base):
    __tablename__ = "custom_place"
    __table_args__ = (
        CheckConstraint("name <> ''", name="ck_custom_place_name"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_custom_place_latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_custom_place_longitude_range"),
    )

    id: Mapped[uuid.UUID] = id_column()
    name: Mapped[str] = mapped_column(String)
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)
    version: Mapped[int] = mapped_column(Integer, default=1)


def enum_check(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    quoted = ",".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({quoted})", name=name)


DATE_PRECISIONS = ("minute", "day", "part_of_day", "month", "season", "year", "decade")


def place_checks(table: str) -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL)", name=f"ck_{table}_coordinates_pair"
        ),
        CheckConstraint(
            "latitude IS NULL OR latitude BETWEEN -90 AND 90", name=f"ck_{table}_latitude_range"
        ),
        CheckConstraint(
            "longitude IS NULL OR longitude BETWEEN -180 AND 180",
            name=f"ck_{table}_longitude_range",
        ),
    )


class Album(Base):
    __tablename__ = "album"
    __table_args__ = place_checks("album")

    id: Mapped[uuid.UUID] = id_column()
    name: Mapped[str] = mapped_column(String)
    envelope_side_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("photo_side.id", use_alter=True, name="fk_album_envelope_side_id")
    )
    # SET NULL keeps a deleted cover side from blocking the delete of its photo or envelope
    cover_side_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "photo_side.id", ondelete="SET NULL", use_alter=True, name="fk_album_cover_side_id"
        )
    )
    description: Mapped[str | None] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(String)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    period_text: Mapped[str | None] = mapped_column(String)
    place_name: Mapped[str | None] = mapped_column(String)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    place_id: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class Photo(Base):
    __tablename__ = "photo"
    __table_args__ = (
        enum_check("date_precision", DATE_PRECISIONS, "ck_photo_date_precision"),
        CheckConstraint(
            "(date_value IS NULL) = (date_precision IS NULL)", name="ck_photo_date_pair"
        ),
        *place_checks("photo"),
        Index("ix_photo_deleted_at_visible_date_value", "deleted_at", "visible", "date_value"),
    )

    id: Mapped[uuid.UUID] = id_column()
    origin_album_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("album.id"))
    scanned_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    visible: Mapped[bool] = mapped_column(Boolean, default=False)
    own_description: Mapped[str | None] = mapped_column(String)
    back_text: Mapped[str | None] = mapped_column(String)
    back_names: Mapped[str | None] = mapped_column(String)
    caption: Mapped[str | None] = mapped_column(String)
    # a calendar value as written on the photo: no time zone
    date_value: Mapped[datetime | None] = mapped_column(DateTime)
    date_precision: Mapped[str | None] = mapped_column(String)
    date_approximate: Mapped[bool] = mapped_column(Boolean, default=False)
    date_text: Mapped[str | None] = mapped_column(String)
    place_name: Mapped[str | None] = mapped_column(String)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    place_id: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    # the front side and its analysed_version the duplicate search compared this photo at; none
    # while the photo is new, back from the trash or newly shown, or has no analysed front
    searched_side_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    searched_version: Mapped[int | None] = mapped_column(Integer)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)

    tags: Mapped[list[Tag]] = relationship(secondary="photo_tag", order_by="Tag.name_key")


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
    # 48 hex characters: the 64-bit hashes of the full image and of its 5 % and 10 % centre trims,
    # for the image turned clockwise by 0, 90, 180 and 270 degrees
    hash_0: Mapped[str | None] = mapped_column(String)
    hash_90: Mapped[str | None] = mapped_column(String)
    hash_180: Mapped[str | None] = mapped_column(String)
    hash_270: Mapped[str | None] = mapped_column(String)
    quality_sharpness: Mapped[float | None] = mapped_column(Float)
    quality_exposure: Mapped[float | None] = mapped_column(Float)
    quality_resolution: Mapped[float | None] = mapped_column(Float)
    quality_total: Mapped[float | None] = mapped_column(Float)
    # the edit_version the hashes and quality values were computed for
    analysed_version: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int | None] = mapped_column(Integer)
    discarded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    discarded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class Tag(Base):
    __tablename__ = "tag"

    id: Mapped[uuid.UUID] = id_column()
    name: Mapped[str] = mapped_column(String)
    name_key: Mapped[str] = mapped_column(String, unique=True)
    system_key: Mapped[str | None] = mapped_column(String, unique=True)


class PhotoTag(Base):
    __tablename__ = "photo_tag"
    __table_args__ = (Index("ix_photo_tag_tag_id", "tag_id"),)

    photo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("photo.id"), primary_key=True)
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tag.id"), primary_key=True)


class ChangeLog(Base):
    __tablename__ = "change_log"
    __table_args__ = (
        Index("ix_change_log_photo_id_changed_at", "photo_id", "changed_at"),
        Index("ix_change_log_batch_id", "batch_id"),
    )

    id: Mapped[uuid.UUID] = id_column()
    photo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("photo.id"))
    field: Mapped[str] = mapped_column(String)
    old_value: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    new_value: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class DuplicatePair(Base):
    __tablename__ = "duplicate_pair"
    __table_args__ = (
        CheckConstraint("photo_a < photo_b", name="ck_duplicate_pair_order"),
        enum_check("kind", ("identical", "similar"), "ck_duplicate_pair_kind"),
        CheckConstraint("rotation IN (0,90,180,270)", name="ck_duplicate_pair_rotation"),
        enum_check("state", ("open", "merged", "not_duplicate"), "ck_duplicate_pair_state"),
        CheckConstraint(
            "(state = 'merged') = (merged_keep IS NOT NULL)", name="ck_duplicate_pair_merged_keep"
        ),
        CheckConstraint(
            "merged_keep IN (photo_a, photo_b)", name="ck_duplicate_pair_merged_keep_in_pair"
        ),
        Index("ix_duplicate_pair_state", "state"),
    )

    photo_a: Mapped[uuid.UUID] = mapped_column(ForeignKey("photo.id"), primary_key=True)
    photo_b: Mapped[uuid.UUID] = mapped_column(ForeignKey("photo.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    distance: Mapped[int] = mapped_column(Integer)
    # degrees clockwise that photo_a is turned to look like photo_b
    rotation: Mapped[int] = mapped_column(Integer, default=0)
    suggested_keep: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo.id"))
    state: Mapped[str] = mapped_column(String, default="open")
    merged_batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    merged_back_side_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo_side.id"))
    merged_displaced_back_side_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("photo_side.id")
    )
    merged_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # the photo that stayed; the other one is in the trash because of this merge
    merged_keep: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


READER_SLOTS = ("reader_1", "reader_2")
READING_TASKS = ("back", "front", "envelope", "orientation", "place_synonym")
SUGGESTION_FIELDS = (
    "date",
    "back_text",
    "names",
    "place",
    "caption",
    "rotation",
    "period",
    "notes",
)
SUGGESTION_ORIGINS = ("model", "album_period", "rule", "lookup")
SUGGESTION_STATES = ("open", "accepted", "edited", "ignored", "auto_saved", "undone", "replaced")
FIELD_ORIGINS = ("manual", "accepted", "auto", "merged")


class AiReader(Base):
    __tablename__ = "ai_reader"
    __table_args__ = (enum_check("slot", READER_SLOTS, "ck_ai_reader_slot"),)

    id: Mapped[uuid.UUID] = id_column()
    slot: Mapped[str] = mapped_column(String, unique=True)
    url: Mapped[str] = mapped_column(String)
    model: Mapped[str] = mapped_column(String)
    secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    external_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    # set from UMSEITIG_MODEL_URL/_NAME at worker start; saving the reader in the app clears it
    from_config: Mapped[bool] = mapped_column(Boolean, default=False)
    # when the vision check passed for the current address, model and key; empty after a change
    vision_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # the AI loop leaves this reader's jobs alone until then
    next_try_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class Reading(Base):
    """What a model returned for one side or place name, unchanged. Rows are only added."""

    __tablename__ = "reading"
    __table_args__ = (
        enum_check("task", READING_TASKS, "ck_reading_task"),
        CheckConstraint(
            "(task = 'place_synonym') = (side_id IS NULL)"
            " AND (task = 'place_synonym') = (input IS NOT NULL)",
            name="ck_reading_side_or_input",
        ),
        Index("ix_reading_task_input", "task", "input"),
        CheckConstraint(
            "reader_slot IS NULL OR reader_slot IN ('reader_1','reader_2')",
            name="ck_reading_reader_slot",
        ),
        Index("ix_reading_side_id_task", "side_id", "task"),
    )

    id: Mapped[uuid.UUID] = id_column()
    side_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo_side.id"))
    # the `place_key` of the name a place_synonym reading is about; empty for side readings
    input: Mapped[str | None] = mapped_column(String)
    task: Mapped[str] = mapped_column(String)
    # empty for tasks no reader does, such as the orientation classifier
    reader_slot: Mapped[str | None] = mapped_column(String)
    model: Mapped[str] = mapped_column(String)
    model_version: Mapped[str | None] = mapped_column(String)
    prompt_version: Mapped[str] = mapped_column(String)
    edit_version: Mapped[int] = mapped_column(Integer)
    # the long edge in pixels of the image the model was shown
    input_edge: Mapped[int | None] = mapped_column(Integer)
    raw_response: Mapped[str | None] = mapped_column(String)
    # null when the answer did not match the schema, see `error`
    result: Mapped[Any | None] = mapped_column(JSON(none_as_null=True))
    error: Mapped[str | None] = mapped_column(String)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Suggestion(Base):
    __tablename__ = "suggestion"
    __table_args__ = (
        CheckConstraint("(photo_id IS NULL) <> (album_id IS NULL)", name="ck_suggestion_target"),
        enum_check("field", SUGGESTION_FIELDS, "ck_suggestion_field"),
        enum_check("origin", SUGGESTION_ORIGINS, "ck_suggestion_origin"),
        enum_check("state", SUGGESTION_STATES, "ck_suggestion_state"),
        Index("ix_suggestion_photo_id_state", "photo_id", "state"),
        Index("ix_suggestion_album_id_state", "album_id", "state"),
    )

    id: Mapped[uuid.UUID] = id_column()
    photo_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo.id"))
    album_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("album.id"))
    side_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photo_side.id"))
    field: Mapped[str] = mapped_column(String)
    value: Mapped[Any] = mapped_column(JSON(none_as_null=True))
    value_key: Mapped[str] = mapped_column(String)
    origin: Mapped[str] = mapped_column(String)
    reading_ids: Mapped[Any] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String, default="open")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)


class FieldOrigin(Base):
    """Who set the current value of a photo field; only `auto` values may be replaced."""

    __tablename__ = "field_origin"
    __table_args__ = (enum_check("origin", FIELD_ORIGINS, "ck_field_origin_origin"),)

    photo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("photo.id"), primary_key=True)
    field: Mapped[str] = mapped_column(String, primary_key=True)
    origin: Mapped[str] = mapped_column(String)
    suggestion_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("suggestion.id"))
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    set_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ExportTarget(Base):
    __tablename__ = "export_target"
    __table_args__ = (enum_check("type", ("folder", "immich"), "ck_export_target_type"),)

    id: Mapped[uuid.UUID] = id_column()
    name: Mapped[str] = mapped_column(String, unique=True)
    type: Mapped[str] = mapped_column(String)
    settings: Mapped[Any] = mapped_column(JSON, default=dict)
    secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ExportRun(Base):
    __tablename__ = "export_run"
    __table_args__ = (
        enum_check("state", ("waiting", "running", "done", "failed"), "ck_export_run_state"),
        enum_check("content_language", ("de", "en"), "ck_export_run_content_language"),
    )

    id: Mapped[uuid.UUID] = id_column()
    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("export_target.id"))
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id"))
    template: Mapped[str] = mapped_column(String)
    content_language: Mapped[str] = mapped_column(String)
    # no foreign key: the album may be deleted later
    album_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    state: Mapped[str] = mapped_column(String, default="waiting")
    # why the run waits (target unreachable, key unreadable); cleared when a batch can start
    error: Mapped[str | None] = mapped_column(String)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ExportItem(Base):
    __tablename__ = "export_item"
    __table_args__ = (
        enum_check(
            "state",
            ("waiting", "sent", "done", "already_there", "skipped", "failed"),
            "ck_export_item_state",
        ),
        Index("ix_export_item_photo_id_state", "photo_id", "state"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("export_run.id"), primary_key=True)
    # no foreign key: export records outlive the purge of their photo
    photo_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    album_name: Mapped[str | None] = mapped_column(String)
    file_name: Mapped[str | None] = mapped_column(String)
    photo_version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String, default="waiting")
    remote_id: Mapped[str | None] = mapped_column(String)
    file_sha256: Mapped[str | None] = mapped_column(String)
    file_sha1: Mapped[str | None] = mapped_column(String)
    # SHA-1 of the builds before the current one that may have reached the target, newest first
    earlier_sha1s: Mapped[list[str] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
