"""duplicates: photo_side.searched_version

Revision ID: 0011
Revises: 0010

The analysis version a side was last compared at, so the duplicate search holds only new or
changed photos against the library. Every row starts as not searched: the first search after the
upgrade compares everything once.
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("photo_side", sa.Column("searched_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("photo_side") as batch:
        batch.drop_column("searched_version")
