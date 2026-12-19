"""duplicates: fingerprints and quality of sides, duplicate pairs

Revision ID: 0007
Revises: 0006
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def side_columns() -> list[sa.Column[Any]]:
    return [
        *(sa.Column(f"hash_{r}", sa.String(), nullable=True) for r in (0, 90, 180, 270)),
        sa.Column("quality_sharpness", sa.Float(), nullable=True),
        sa.Column("quality_exposure", sa.Float(), nullable=True),
        sa.Column("quality_resolution", sa.Float(), nullable=True),
        sa.Column("quality_total", sa.Float(), nullable=True),
        sa.Column("analysed_version", sa.Integer(), nullable=True),
    ]


def upgrade() -> None:
    with op.batch_alter_table("photo_side") as batch:
        for column in side_columns():
            batch.add_column(column)
    op.create_table(
        "duplicate_pair",
        sa.Column("photo_a", sa.Uuid(), nullable=False),
        sa.Column("photo_b", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("distance", sa.Integer(), nullable=False),
        sa.Column("rotation", sa.Integer(), nullable=False),
        sa.Column("suggested_keep", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("merged_batch_id", sa.Uuid(), nullable=True),
        sa.Column("merged_back_side_id", sa.Uuid(), nullable=True),
        sa.Column("merged_displaced_back_side_id", sa.Uuid(), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_keep", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("photo_a < photo_b", name="ck_duplicate_pair_order"),
        sa.CheckConstraint("kind IN ('identical','similar')", name="ck_duplicate_pair_kind"),
        sa.CheckConstraint("rotation IN (0,90,180,270)", name="ck_duplicate_pair_rotation"),
        sa.CheckConstraint(
            "state IN ('open','merged','not_duplicate')", name="ck_duplicate_pair_state"
        ),
        sa.CheckConstraint(
            "(state = 'merged') = (merged_keep IS NOT NULL)", name="ck_duplicate_pair_merged_keep"
        ),
        sa.CheckConstraint(
            "merged_keep IN (photo_a, photo_b)", name="ck_duplicate_pair_merged_keep_in_pair"
        ),
        sa.ForeignKeyConstraint(["photo_a"], ["photo.id"], name="fk_duplicate_pair_photo_a"),
        sa.ForeignKeyConstraint(["photo_b"], ["photo.id"], name="fk_duplicate_pair_photo_b"),
        sa.ForeignKeyConstraint(
            ["merged_keep"], ["photo.id"], name="fk_duplicate_pair_merged_keep"
        ),
        sa.ForeignKeyConstraint(
            ["suggested_keep"], ["photo.id"], name="fk_duplicate_pair_suggested_keep"
        ),
        sa.ForeignKeyConstraint(
            ["merged_back_side_id"], ["photo_side.id"], name="fk_duplicate_pair_merged_back_side_id"
        ),
        sa.ForeignKeyConstraint(
            ["merged_displaced_back_side_id"],
            ["photo_side.id"],
            name="fk_duplicate_pair_merged_displaced_back_side_id",
        ),
        sa.PrimaryKeyConstraint("photo_a", "photo_b", name="pk_duplicate_pair"),
    )
    op.create_index("ix_duplicate_pair_state", "duplicate_pair", ["state"])


def downgrade() -> None:
    op.drop_table("duplicate_pair")
    with op.batch_alter_table("photo_side") as batch:
        for column in side_columns():
            batch.drop_column(column.name)
