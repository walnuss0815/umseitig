"""readers: the one from the configuration, and the vision check

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_reader",
        sa.Column("from_config", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("ai_reader", sa.Column("vision_ok_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ai_reader") as batch:
        batch.drop_column("vision_ok_at")
        batch.drop_column("from_config")
