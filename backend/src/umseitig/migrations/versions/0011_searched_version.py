"""duplicates: photo.searched_side_id and searched_version

Revision ID: 0011
Revises: 0010

The front side and its analysis version a photo was last compared at, so the duplicate search holds
only new or changed photos against the library. Every row starts as not searched: the first search
after the upgrade compares everything once.
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("photo") as batch:
        batch.add_column(sa.Column("searched_side_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("searched_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("photo") as batch:
        batch.drop_column("searched_version")
        batch.drop_column("searched_side_id")
