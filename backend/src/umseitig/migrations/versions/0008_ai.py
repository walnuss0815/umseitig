"""ai: readers, readings, suggestions and the origin of field values

Revision ID: 0008
Revises: 0007

Every value a person typed before this revision counts as confirmed, so the backfill marks it
`manual`: a field that holds a value and has a change by a person in `change_log`, and a field that
holds a value although `change_log` has no entry for it. Nothing but a person could set a value
until now, so the second kind has a person behind it too, only without a known user. An empty field
has no origin, also if a person cleared it.
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

# the fields an analysis may suggest; a copy, because a migration must not follow the app's code
ORIGIN_FIELDS = (
    "date",
    "back_text",
    "back_names",
    "caption",
    "place",
    "front.rotation",
    "back.rotation",
)

when = sa.DateTime(timezone=True)
change_log = sa.table(
    "change_log",
    sa.column("id", sa.Uuid()),
    sa.column("photo_id", sa.Uuid()),
    sa.column("field", sa.String()),
    sa.column("changed_by", sa.Uuid()),
    sa.column("changed_at", when),
)
photo = sa.table(
    "photo",
    sa.column("id", sa.Uuid()),
    sa.column("date_value", sa.DateTime()),
    sa.column("date_text", sa.String()),
    sa.column("back_text", sa.String()),
    sa.column("back_names", sa.String()),
    sa.column("caption", sa.String()),
    sa.column("place_name", sa.String()),
    sa.column("latitude", sa.Float()),
    sa.column("updated_at", when),
)
field_origin = sa.table(
    "field_origin",
    sa.column("photo_id", sa.Uuid()),
    sa.column("field", sa.String()),
    sa.column("origin", sa.String()),
    sa.column("set_by", sa.Uuid()),
    sa.column("set_at", when),
)


def _text(column: sa.ColumnElement[str]) -> sa.ColumnElement[bool]:
    return sa.and_(column.is_not(None), column != "")


def _backfill() -> None:
    conn = op.get_bind()
    columns = ["photo_id", "field", "origin", "set_by", "set_at"]
    # an empty field has no origin: it holds nothing that could be confirmed
    held = {
        "date": sa.or_(photo.c.date_value.is_not(None), _text(photo.c.date_text)),
        "back_text": _text(photo.c.back_text),
        "back_names": _text(photo.c.back_names),
        "caption": _text(photo.c.caption),
        "place": sa.or_(_text(photo.c.place_name), photo.c.latitude.is_not(None)),
    }
    changes = (
        sa.select(
            change_log.c.photo_id,
            change_log.c.field,
            change_log.c.changed_by,
            change_log.c.changed_at,
            sa.func.row_number()
            .over(
                partition_by=(change_log.c.photo_id, change_log.c.field),
                order_by=(change_log.c.changed_at.desc(), change_log.c.id.desc()),
            )
            .label("newest"),
        )
        .where(change_log.c.changed_by.is_not(None), change_log.c.field.in_(ORIGIN_FIELDS))
        .subquery()
    )
    conn.execute(
        sa.insert(field_origin).from_select(
            columns,
            sa.select(
                changes.c.photo_id,
                changes.c.field,
                sa.literal_column("'manual'"),
                changes.c.changed_by,
                changes.c.changed_at,
            )
            .join(photo, photo.c.id == changes.c.photo_id)
            .where(
                changes.c.newest == 1,
                sa.or_(
                    changes.c.field.like("%.rotation"),  # 0 is a value too
                    *(sa.and_(changes.c.field == f, c) for f, c in held.items()),
                ),
            ),
        )
    )
    without_origin: list[sa.Select[Any]] = [
        sa.select(
            photo.c.id,
            sa.literal_column(f"'{field}'"),
            sa.literal_column("'manual'"),
            sa.cast(sa.null(), sa.Uuid()),
            photo.c.updated_at,
        ).where(
            condition,
            ~sa.exists().where(
                field_origin.c.photo_id == photo.c.id, field_origin.c.field == field
            ),
        )
        for field, condition in held.items()
    ]
    conn.execute(sa.insert(field_origin).from_select(columns, sa.union_all(*without_origin)))


def _check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} IN ({','.join(repr(v) for v in values)})", name=name)


def upgrade() -> None:
    op.create_table(
        "ai_reader",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slot", sa.String(), nullable=False),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("secret", sa.LargeBinary(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("external_confirmed", sa.Boolean(), nullable=False),
        sa.Column("from_config", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("vision_ok_at", when, nullable=True),
        sa.Column("next_try_at", when, nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("last_seen_at", when, nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("created_at", when, nullable=False),
        sa.Column("updated_at", when, nullable=False),
        _check("slot", ("reader_1", "reader_2"), "ck_ai_reader_slot"),
        sa.PrimaryKeyConstraint("id", name="pk_ai_reader"),
        sa.UniqueConstraint("slot", name="uq_ai_reader_slot"),
    )
    op.create_table(
        "reading",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("side_id", sa.Uuid(), nullable=False),
        sa.Column("task", sa.String(), nullable=False),
        sa.Column("reader_slot", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("model_version", sa.String(), nullable=True),
        sa.Column("prompt_version", sa.String(), nullable=False),
        sa.Column("edit_version", sa.Integer(), nullable=False),
        sa.Column("input_edge", sa.Integer(), nullable=True),
        sa.Column("raw_response", sa.String(), nullable=True),
        sa.Column("result", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", when, nullable=False),
        _check("task", ("back", "front", "envelope", "orientation"), "ck_reading_task"),
        sa.CheckConstraint(
            "reader_slot IS NULL OR reader_slot IN ('reader_1','reader_2')",
            name="ck_reading_reader_slot",
        ),
        sa.ForeignKeyConstraint(["side_id"], ["photo_side.id"], name="fk_reading_side_id"),
        sa.PrimaryKeyConstraint("id", name="pk_reading"),
    )
    op.create_index("ix_reading_side_id_task", "reading", ["side_id", "task"])
    op.create_table(
        "suggestion",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=True),
        sa.Column("album_id", sa.Uuid(), nullable=True),
        sa.Column("side_id", sa.Uuid(), nullable=True),
        sa.Column("field", sa.String(), nullable=False),
        sa.Column("value", sa.JSON(none_as_null=True), nullable=False),
        sa.Column("value_key", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("reading_ids", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", when, nullable=True),
        sa.Column("created_at", when, nullable=False),
        sa.Column("updated_at", when, nullable=False),
        sa.CheckConstraint("(photo_id IS NULL) <> (album_id IS NULL)", name="ck_suggestion_target"),
        _check(
            "field",
            ("date", "back_text", "names", "place", "caption", "rotation", "period", "notes"),
            "ck_suggestion_field",
        ),
        _check("origin", ("model", "album_period", "rule"), "ck_suggestion_origin"),
        _check(
            "state",
            ("open", "accepted", "edited", "ignored", "auto_saved", "undone", "replaced"),
            "ck_suggestion_state",
        ),
        sa.ForeignKeyConstraint(["photo_id"], ["photo.id"], name="fk_suggestion_photo_id"),
        sa.ForeignKeyConstraint(["album_id"], ["album.id"], name="fk_suggestion_album_id"),
        sa.ForeignKeyConstraint(["side_id"], ["photo_side.id"], name="fk_suggestion_side_id"),
        sa.ForeignKeyConstraint(["decided_by"], ["user.id"], name="fk_suggestion_decided_by"),
        sa.PrimaryKeyConstraint("id", name="pk_suggestion"),
    )
    op.create_index("ix_suggestion_photo_id_state", "suggestion", ["photo_id", "state"])
    op.create_index("ix_suggestion_album_id_state", "suggestion", ["album_id", "state"])
    op.create_table(
        "field_origin",
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("field", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("suggestion_id", sa.Uuid(), nullable=True),
        sa.Column("set_by", sa.Uuid(), nullable=True),
        sa.Column("set_at", when, nullable=False),
        _check("origin", ("manual", "accepted", "auto", "merged"), "ck_field_origin_origin"),
        sa.ForeignKeyConstraint(["photo_id"], ["photo.id"], name="fk_field_origin_photo_id"),
        sa.ForeignKeyConstraint(
            ["suggestion_id"], ["suggestion.id"], name="fk_field_origin_suggestion_id"
        ),
        sa.ForeignKeyConstraint(["set_by"], ["user.id"], name="fk_field_origin_set_by"),
        sa.PrimaryKeyConstraint("photo_id", "field", name="pk_field_origin"),
    )
    _backfill()


def downgrade() -> None:
    op.drop_table("field_origin")
    op.drop_table("suggestion")
    op.drop_table("reading")
    op.drop_table("ai_reader")
