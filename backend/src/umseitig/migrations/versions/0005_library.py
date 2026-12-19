"""library: photo fields, album fields, tags and the change log

Revision ID: 0005
Revises: 0004
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

PRECISIONS = "'minute','day','month','season','year','decade'"


def place_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("place_name", sa.String(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("place_id", sa.Integer(), nullable=True),
    ]


def place_checks(table: str) -> list[tuple[str, str]]:
    return [
        (f"ck_{table}_coordinates_pair", "(latitude IS NULL) = (longitude IS NULL)"),
        (f"ck_{table}_latitude_range", "latitude IS NULL OR latitude BETWEEN -90 AND 90"),
        (f"ck_{table}_longitude_range", "longitude IS NULL OR longitude BETWEEN -180 AND 180"),
    ]


PHOTO_CHECKS = [
    ("ck_photo_date_precision", f"date_precision IN ({PRECISIONS})"),
    ("ck_photo_date_pair", "(date_value IS NULL) = (date_precision IS NULL)"),
    *place_checks("photo"),
]


def photo_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("own_description", sa.String(), nullable=True),
        sa.Column("back_text", sa.String(), nullable=True),
        sa.Column("back_names", sa.String(), nullable=True),
        sa.Column("caption", sa.String(), nullable=True),
        sa.Column("date_value", sa.DateTime(), nullable=True),
        sa.Column("date_precision", sa.String(), nullable=True),
        sa.Column("date_approximate", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("date_text", sa.String(), nullable=True),
        *place_columns(),
    ]


def album_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("cover_side_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("period_text", sa.String(), nullable=True),
        *place_columns(),
    ]


def upgrade() -> None:
    with op.batch_alter_table("photo") as batch:
        for column in photo_columns():
            batch.add_column(column)
        for name, condition in PHOTO_CHECKS:
            batch.create_check_constraint(name, condition)
    op.create_index(
        "ix_photo_deleted_at_visible_date_value", "photo", ["deleted_at", "visible", "date_value"]
    )
    with op.batch_alter_table("album") as batch:
        for column in album_columns():
            batch.add_column(column)
        for name, condition in place_checks("album"):
            batch.create_check_constraint(name, condition)
        batch.create_foreign_key(
            "fk_album_cover_side_id", "photo_side", ["cover_side_id"], ["id"], ondelete="SET NULL"
        )
    op.create_table(
        "tag",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("name_key", sa.String(), nullable=False),
        sa.Column("system_key", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_tag"),
        sa.UniqueConstraint("name_key", name="uq_tag_name_key"),
        sa.UniqueConstraint("system_key", name="uq_tag_system_key"),
    )
    op.create_table(
        "photo_tag",
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("tag_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["photo_id"], ["photo.id"], name="fk_photo_tag_photo_id"),
        sa.ForeignKeyConstraint(["tag_id"], ["tag.id"], name="fk_photo_tag_tag_id"),
        sa.PrimaryKeyConstraint("photo_id", "tag_id", name="pk_photo_tag"),
    )
    op.create_index("ix_photo_tag_tag_id", "photo_tag", ["tag_id"])
    op.create_table(
        "change_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("field", sa.String(), nullable=False),
        sa.Column("old_value", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("new_value", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["photo_id"], ["photo.id"], name="fk_change_log_photo_id"),
        sa.ForeignKeyConstraint(["changed_by"], ["user.id"], name="fk_change_log_changed_by"),
        sa.PrimaryKeyConstraint("id", name="pk_change_log"),
    )
    op.create_index("ix_change_log_photo_id_changed_at", "change_log", ["photo_id", "changed_at"])
    op.create_index("ix_change_log_batch_id", "change_log", ["batch_id"])


def downgrade() -> None:
    op.drop_table("change_log")
    op.drop_table("photo_tag")
    op.drop_table("tag")
    with op.batch_alter_table("album") as batch:
        batch.drop_constraint("fk_album_cover_side_id", type_="foreignkey")
        for name, _ in place_checks("album"):
            batch.drop_constraint(name, type_="check")
        for column in album_columns():
            batch.drop_column(column.name)
    op.drop_index("ix_photo_deleted_at_visible_date_value", table_name="photo")
    with op.batch_alter_table("photo") as batch:
        for name, _ in PHOTO_CHECKS:
            batch.drop_constraint(name, type_="check")
        for column in photo_columns():
            batch.drop_column(column.name)
