"""import data model

Revision ID: 0002
Revises: 0001
"""

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

OPEN_FOLDER_SESSION = sa.text("state IN ('active','stopping') AND kind = 'folder'")
OPEN_SOURCE_FILE = sa.text("state IN ('seen','ready')")
HAS_PHOTO = sa.text("photo_id IS NOT NULL")


def timestamps() -> list[sa.Column[datetime]]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    # album.envelope_side_id is added last: photo_side depends on tables that depend on album
    op.create_table(
        "album",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("envelope_side_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_album"),
    )
    op.create_table(
        "photo",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("origin_album_id", sa.Uuid(), nullable=True),
        sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("visible", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.Uuid(), nullable=True),
        *timestamps(),
        sa.ForeignKeyConstraint(["origin_album_id"], ["album.id"], name="fk_photo_origin_album_id"),
        sa.ForeignKeyConstraint(["deleted_by"], ["user.id"], name="fk_photo_deleted_by"),
        sa.PrimaryKeyConstraint("id", name="pk_photo"),
    )
    op.create_table(
        "album_photo",
        sa.Column("album_id", sa.Uuid(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["album_id"], ["album.id"], name="fk_album_photo_album_id"),
        sa.ForeignKeyConstraint(["photo_id"], ["photo.id"], name="fk_album_photo_photo_id"),
        sa.PrimaryKeyConstraint("album_id", "photo_id", name="pk_album_photo"),
    )
    op.create_table(
        "import_session",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("album_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("pairing_mode", sa.String(), nullable=False),
        sa.Column("expects_envelope", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_file_at", sa.DateTime(timezone=True), nullable=True),
        *timestamps(),
        sa.CheckConstraint("kind IN ('folder','upload')", name="ck_import_session_kind"),
        sa.CheckConstraint(
            "pairing_mode IN ('two_page','scan_order','fronts_only')",
            name="ck_import_session_pairing_mode",
        ),
        sa.CheckConstraint(
            "state IN ('active','stopping','checking','closed')", name="ck_import_session_state"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], name="fk_import_session_user_id"),
        sa.ForeignKeyConstraint(["album_id"], ["album.id"], name="fk_import_session_album_id"),
        sa.PrimaryKeyConstraint("id", name="pk_import_session"),
    )
    op.create_index(
        "one_open_session",
        "import_session",
        ["user_id"],
        unique=True,
        sqlite_where=OPEN_FOLDER_SESSION,
        postgresql_where=OPEN_FOLDER_SESSION,
    )
    op.create_table(
        "import_load",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"], ["import_session.id"], name="fk_import_load_session_id"
        ),
        sa.ForeignKeyConstraint(["confirmed_by"], ["user.id"], name="fk_import_load_confirmed_by"),
        sa.PrimaryKeyConstraint("session_id", "number", name="pk_import_load"),
    )
    op.create_table(
        "source_file",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("imported_by", sa.Uuid(), nullable=True),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("source_path", sa.String(), nullable=True),
        sa.Column("source_size", sa.BigInteger(), nullable=True),
        sa.Column("source_mtime", sa.Float(), nullable=True),
        sa.Column("source_removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_change_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stable_passes", sa.Integer(), nullable=False),
        sa.Column("load_number", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(), nullable=True),
        sa.Column("stored_relpath", sa.String(), nullable=True),
        sa.Column("media_type", sa.String(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("error", sa.String(), nullable=True),
        *timestamps(),
        sa.CheckConstraint("channel IN ('folder','upload')", name="ck_source_file_channel"),
        sa.CheckConstraint(
            "state IN ('seen','ready','imported','failed')", name="ck_source_file_state"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["import_session.id"], name="fk_source_file_session_id"
        ),
        sa.ForeignKeyConstraint(["imported_by"], ["user.id"], name="fk_source_file_imported_by"),
        sa.PrimaryKeyConstraint("id", name="pk_source_file"),
    )
    op.create_index("ix_source_file_state", "source_file", ["state"])
    op.create_index("ix_source_file_session_id", "source_file", ["session_id"])
    op.create_index("ix_source_file_sha256", "source_file", ["sha256"])
    op.create_index("ix_source_file_source_path", "source_file", ["source_path"])
    op.create_index(
        "one_open_row_per_path",
        "source_file",
        ["source_path"],
        unique=True,
        sqlite_where=OPEN_SOURCE_FILE,
        postgresql_where=OPEN_SOURCE_FILE,
    )
    op.create_index("ix_job_dedupe_key", "job", ["dedupe_key"])
    op.create_table(
        "photo_side",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_file_id", sa.Uuid(), nullable=False),
        sa.Column("page_index", sa.Integer(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("dpi", sa.Integer(), nullable=True),
        sa.Column("is_blank", sa.Boolean(), nullable=True),
        sa.Column("looks_like_photo", sa.Boolean(), nullable=True),
        sa.Column("rotation", sa.Integer(), nullable=False),
        sa.Column("crop", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("crop_origin", sa.String(), nullable=False),
        sa.Column("edit_version", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("discarded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discarded_by", sa.Uuid(), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "kind IN ('pending','front','back','envelope')", name="ck_photo_side_kind"
        ),
        sa.CheckConstraint("rotation IN (0,90,180,270)", name="ck_photo_side_rotation"),
        sa.CheckConstraint(
            "crop_origin IN ('none','auto','unsure','manual')", name="ck_photo_side_crop_origin"
        ),
        sa.CheckConstraint("kind <> 'front' OR photo_id IS NOT NULL", name="ck_photo_side_front"),
        sa.CheckConstraint(
            "kind NOT IN ('envelope','pending') OR photo_id IS NULL", name="ck_photo_side_loose"
        ),
        sa.ForeignKeyConstraint(
            ["source_file_id"], ["source_file.id"], name="fk_photo_side_source_file_id"
        ),
        sa.ForeignKeyConstraint(["photo_id"], ["photo.id"], name="fk_photo_side_photo_id"),
        sa.ForeignKeyConstraint(["discarded_by"], ["user.id"], name="fk_photo_side_discarded_by"),
        sa.PrimaryKeyConstraint("id", name="pk_photo_side"),
        sa.UniqueConstraint("source_file_id", "page_index", name="uq_photo_side_page"),
    )
    op.create_index(
        "one_side_per_photo",
        "photo_side",
        ["photo_id", "kind"],
        unique=True,
        sqlite_where=HAS_PHOTO,
        postgresql_where=HAS_PHOTO,
    )
    with op.batch_alter_table("album") as batch:
        batch.create_foreign_key(
            "fk_album_envelope_side_id", "photo_side", ["envelope_side_id"], ["id"]
        )


def downgrade() -> None:
    op.drop_index("ix_job_dedupe_key", table_name="job")
    with op.batch_alter_table("album") as batch:
        batch.drop_constraint("fk_album_envelope_side_id", type_="foreignkey")
    for table in (
        "photo_side",
        "source_file",
        "import_load",
        "import_session",
        "album_photo",
        "photo",
        "album",
    ):
        op.drop_table(table)
