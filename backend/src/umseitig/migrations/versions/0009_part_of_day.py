"""dates: precision part_of_day

Revision ID: 0009
Revises: 0008

Only the check on `photo.date_precision` is widened; no row changes on upgrade. The downgrade turns
a part of the day into a day, which keeps the stored value.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

# copies, because a migration must not follow the app's code
OLD = ("minute", "day", "month", "season", "year", "decade")
NEW = ("minute", "day", "part_of_day", "month", "season", "year", "decade")
NAME = "ck_photo_date_precision"


def _precision_check(values: tuple[str, ...]) -> None:
    quoted = ",".join(f"'{v}'" for v in values)
    with op.batch_alter_table("photo") as batch:
        batch.drop_constraint(NAME, type_="check")
        batch.create_check_constraint(NAME, sa.text(f"date_precision IN ({quoted})"))


def upgrade() -> None:
    _precision_check(NEW)


def downgrade() -> None:
    op.execute("UPDATE photo SET date_precision = 'day' WHERE date_precision = 'part_of_day'")
    _precision_check(OLD)
