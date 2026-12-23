"""export: export_item.earlier_sha1s

Revision ID: 0012
Revises: 0011

The SHA-1 of the builds of an item before its current one that may have reached the target, newest
first, so that a retry still recognises a file an earlier try placed after the photo changed. Rows
that exist start without any.
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("export_item") as batch:
        batch.add_column(sa.Column("earlier_sha1s", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("export_item") as batch:
        batch.drop_column("earlier_sha1s")
