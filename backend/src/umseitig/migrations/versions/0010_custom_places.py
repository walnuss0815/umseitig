"""places: custom places, place synonym readings and the lookup origin

Revision ID: 0010
Revises: 0009

A place synonym reading is about a name, not a side: `reading.side_id` may be empty and `input`
holds the name. The downgrade turns the open "lookup" suggestions into "model" ones, marks the open
ones that name a custom place as replaced and deletes the synonym readings, which no older version
can hold.
"""

import sqlalchemy as sa
from alembic import op
from alembic.operations import BatchOperations

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

# copies, because a migration must not follow the app's code
OLD_TASKS = ("back", "front", "envelope", "orientation")
NEW_TASKS = (*OLD_TASKS, "place_synonym")
OLD_ORIGINS = ("model", "album_period", "rule")
NEW_ORIGINS = (*OLD_ORIGINS, "lookup")
SIDE_OR_INPUT = (
    "(task = 'place_synonym') = (side_id IS NULL)"
    " AND (task = 'place_synonym') = (input IS NOT NULL)"
)


def _in(column: str, values: tuple[str, ...]) -> sa.TextClause:
    return sa.text(f"{column} IN ({','.join(f"'{v}'" for v in values)})")


def _task_check(batch: BatchOperations, values: tuple[str, ...]) -> None:
    batch.drop_constraint("ck_reading_task", type_="check")
    batch.create_check_constraint("ck_reading_task", _in("task", values))


def _origin_check(values: tuple[str, ...]) -> None:
    with op.batch_alter_table("suggestion") as batch:
        batch.drop_constraint("ck_suggestion_origin", type_="check")
        batch.create_check_constraint("ck_suggestion_origin", _in("origin", values))


def upgrade() -> None:
    when = sa.DateTime(timezone=True)
    op.create_table(
        "custom_place",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", when, nullable=False),
        sa.Column("updated_at", when, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("name <> ''", name="ck_custom_place_name"),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_custom_place_latitude_range"),
        sa.CheckConstraint(
            "longitude BETWEEN -180 AND 180", name="ck_custom_place_longitude_range"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["user.id"], name="fk_custom_place_created_by"),
        sa.PrimaryKeyConstraint("id", name="pk_custom_place"),
    )
    with op.batch_alter_table("reading") as batch:
        batch.alter_column("side_id", existing_type=sa.Uuid(), nullable=True)
        batch.add_column(sa.Column("input", sa.String(), nullable=True))
        _task_check(batch, NEW_TASKS)
        batch.create_check_constraint("ck_reading_side_or_input", sa.text(SIDE_OR_INPUT))
        batch.create_index("ix_reading_task_input", ["task", "input"])
    _origin_check(NEW_ORIGINS)


def downgrade() -> None:
    retire = "UPDATE suggestion SET state = 'replaced' WHERE state = 'open' AND field = 'place'"
    # an older version knows no custom place: its coordinates are not for it to offer
    if op.get_bind().dialect.name == "sqlite":
        op.execute(retire + " AND json_extract(value, '$.source') = 'custom'")
    else:
        op.execute(retire + " AND value ->> 'source' = 'custom'")
    op.execute("UPDATE suggestion SET origin = 'model' WHERE origin = 'lookup'")
    op.execute("DELETE FROM reading WHERE task = 'place_synonym'")
    _origin_check(OLD_ORIGINS)
    with op.batch_alter_table("reading") as batch:
        batch.drop_constraint("ck_reading_side_or_input", type_="check")
        batch.drop_index("ix_reading_task_input")
        _task_check(batch, OLD_TASKS)
        batch.drop_column("input")
        batch.alter_column("side_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_table("custom_place")
