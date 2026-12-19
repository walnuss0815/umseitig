"""export: targets, runs and items

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "export_target",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("secret", sa.LargeBinary(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("type IN ('folder','immich')", name="ck_export_target_type"),
        sa.PrimaryKeyConstraint("id", name="pk_export_target"),
        sa.UniqueConstraint("name", name="uq_export_target_name"),
    )
    op.create_table(
        "export_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("started_by", sa.Uuid(), nullable=True),
        sa.Column("template", sa.String(), nullable=False),
        sa.Column("content_language", sa.String(), nullable=False),
        sa.Column("album_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('waiting','running','done','failed')", name="ck_export_run_state"
        ),
        sa.CheckConstraint(
            "content_language IN ('de','en')", name="ck_export_run_content_language"
        ),
        sa.ForeignKeyConstraint(
            ["target_id"], ["export_target.id"], name="fk_export_run_target_id"
        ),
        sa.ForeignKeyConstraint(["started_by"], ["user.id"], name="fk_export_run_started_by"),
        sa.PrimaryKeyConstraint("id", name="pk_export_run"),
    )
    op.create_table(
        "export_item",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("album_name", sa.String(), nullable=True),
        sa.Column("file_name", sa.String(), nullable=True),
        sa.Column("photo_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("remote_id", sa.String(), nullable=True),
        sa.Column("file_sha256", sa.String(), nullable=True),
        sa.Column("file_sha1", sa.String(), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "state IN ('waiting','sent','done','already_there','skipped','failed')",
            name="ck_export_item_state",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["export_run.id"], name="fk_export_item_run_id"),
        sa.PrimaryKeyConstraint("run_id", "photo_id", name="pk_export_item"),
    )
    op.create_index("ix_export_item_photo_id_state", "export_item", ["photo_id", "state"])


def downgrade() -> None:
    op.drop_table("export_item")
    op.drop_table("export_run")
    op.drop_table("export_target")
