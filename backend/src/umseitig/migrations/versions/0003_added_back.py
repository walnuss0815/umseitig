"""mark files that were added as the back of a photo

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

source_file = sa.table(
    "source_file",
    sa.column("session_id", sa.Uuid()),
    sa.column("load_number", sa.Integer()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("added_back", sa.Boolean()),
)
import_load = sa.table(
    "import_load",
    sa.column("session_id", sa.Uuid()),
    sa.column("number", sa.Integer()),
    sa.column("closed_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    op.add_column(
        "source_file",
        sa.Column("added_back", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # a back is only added to a closed load, which it copies the number of; every other file of a
    # load exists before the load closes
    op.execute(
        sa.update(source_file)
        .values(added_back=sa.true())
        .where(
            sa.exists().where(
                import_load.c.session_id == source_file.c.session_id,
                import_load.c.number == source_file.c.load_number,
                import_load.c.closed_at.is_not(None),
                import_load.c.closed_at < source_file.c.created_at,
            )
        )
    )


def downgrade() -> None:
    with op.batch_alter_table("source_file") as batch:
        batch.drop_column("added_back")
