import datetime as dt
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.test_import_models import make_side, make_source
from umseitig.config import Settings
from umseitig.db import _config, migrate
from umseitig.models import Album, ChangeLog, Photo, Tag

NOW = dt.datetime(2026, 1, 1, 12, tzinfo=dt.UTC)


def test_photo_defaults(db: Session) -> None:
    photo = Photo()
    db.add(photo)
    db.flush()
    assert (photo.date_value, photo.date_approximate, photo.place_id) == (None, False, None)


def test_dated_photo_round_trips_as_naive_value(db: Session) -> None:
    value = dt.datetime(1974, 6, 1)
    photo = Photo(date_value=value, date_precision="season", date_approximate=True)
    db.add(photo)
    db.commit()
    db.refresh(photo)
    assert photo.date_value == value
    assert photo.date_value.tzinfo is None


@pytest.mark.parametrize(
    "fields",
    [
        {"date_value": dt.datetime(1974, 6, 1)},
        {"date_precision": "year"},
        {"date_value": dt.datetime(1974, 6, 1), "date_precision": "week"},
    ],
)
def test_date_needs_value_and_known_precision(db: Session, fields: dict[str, Any]) -> None:
    db.add(Photo(**fields))
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.parametrize(
    "precision", ["minute", "day", "part_of_day", "month", "season", "year", "decade"]
)
def test_every_precision_is_accepted(db: Session, precision: str) -> None:
    db.add(Photo(date_value=dt.datetime(1974, 6, 1), date_precision=precision))
    db.flush()


def test_downgrade_turns_part_of_day_into_day(
    settings: Settings, engine: Engine, db: Session
) -> None:
    photo = Photo(date_value=dt.datetime(1974, 6, 14, 19), date_precision="part_of_day")
    db.add(photo)
    db.commit()
    command.downgrade(_config(settings.database_url), "0008")
    db.expire_all()
    row = db.execute(
        sa.select(Photo.date_precision, Photo.date_value)
    ).one()  # newer columns are gone
    assert tuple(row) == ("day", dt.datetime(1974, 6, 14, 19))
    with pytest.raises(IntegrityError):  # the old check does not know it
        db.execute(
            sa.insert(Photo).values(
                date_value=dt.datetime(1974, 6, 14, 9), date_precision="part_of_day"
            )
        )
    db.rollback()  # PostgreSQL: the migration waits for every reader of the table
    migrate(settings.database_url)
    db.add(Photo(date_value=dt.datetime(1974, 6, 14, 9), date_precision="part_of_day"))
    db.commit()


@pytest.mark.parametrize("model", [Photo, Album])
@pytest.mark.parametrize(
    ("latitude", "longitude", "valid"),
    [
        (None, None, True),
        (48.1, 11.5, True),
        (-90.0, 180.0, True),
        (90.0, -180.0, True),
        (48.1, None, False),
        (None, 11.5, False),
        (90.1, 0.0, False),
        (-90.1, 0.0, False),
        (0.0, 180.1, False),
        (0.0, -180.1, False),
    ],
)
def test_coordinates_come_in_pairs_and_ranges(
    db: Session, model: type[Photo | Album], latitude: float, longitude: float, valid: bool
) -> None:
    fields: dict[str, Any] = {"latitude": latitude, "longitude": longitude}
    if model is Album:
        fields["name"] = "Holiday"
    db.add(model(**fields))
    if valid:
        db.flush()
    else:
        with pytest.raises(IntegrityError):
            db.flush()


def test_tag_keys_are_unique(db: Session) -> None:
    db.add_all([Tag(name="A", name_key="a"), Tag(name="B", name_key="b")])
    db.flush()  # several tags without a system key are fine
    db.add(Tag(name="a", name_key="a"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add_all([Tag(name="X", name_key="x", system_key="s"), Tag(name="Y", name_key="y")])
    db.flush()
    db.add(Tag(name="Z", name_key="z", system_key="s"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_photo_tags_are_sorted_by_key(db: Session) -> None:
    photo = Photo()
    photo.tags = [Tag(name="Zoo", name_key="zoo"), Tag(name="Anna", name_key="anna")]
    db.add(photo)
    db.commit()
    db.refresh(photo)
    assert [tag.name for tag in photo.tags] == ["Anna", "Zoo"]


def test_change_log_keeps_json_values(db: Session) -> None:
    photo = Photo()
    db.add(photo)
    db.flush()
    batch = uuid.uuid4()
    db.add(
        ChangeLog(
            photo_id=photo.id,
            field="date",
            old_value=None,
            new_value={"value": "1974-06-01T00:00:00"},
            batch_id=batch,
        )
    )
    db.commit()
    row = db.query(ChangeLog).one()
    assert (row.old_value, row.new_value, row.batch_id) == (
        None,
        {"value": "1974-06-01T00:00:00"},
        batch,
    )
    assert row.changed_at.tzinfo is not None


def test_cover_side_is_cleared_when_its_side_goes(db: Session) -> None:
    source = make_source(db)
    side = make_side(source)
    db.add(side)
    db.flush()
    album = Album(name="Holiday", cover_side_id=side.id)
    db.add(album)
    db.commit()
    db.delete(side)
    db.commit()
    db.refresh(album)
    assert album.cover_side_id is None


def test_new_tables_and_indexes_exist(engine: Engine) -> None:
    names = inspect(engine)
    assert {"tag", "photo_tag", "change_log"} <= set(names.get_table_names())
    assert {i["name"] for i in names.get_indexes("photo")} >= {
        "ix_photo_deleted_at_visible_date_value"
    }
    assert {i["name"] for i in names.get_indexes("photo_tag")} == {"ix_photo_tag_tag_id"}
    assert {i["name"] for i in names.get_indexes("change_log")} == {
        "ix_change_log_photo_id_changed_at",
        "ix_change_log_batch_id",
    }


def test_upgrade_keeps_rows_and_downgrade_removes_everything(
    settings: Settings, engine: Engine
) -> None:
    config = _config(settings.database_url)
    command.downgrade(config, "0004")
    inspector = inspect(engine)
    assert "date_value" not in {c["name"] for c in inspector.get_columns("photo")}
    when = sa.DateTime(timezone=True)
    source_id, side_id, photo_id, album_id = (uuid.uuid4() for _ in range(4))
    stamps = {"created_at": NOW, "updated_at": NOW}

    with engine.begin() as conn:
        conn.execute(
            sa.insert(
                sa.table(
                    "album",
                    sa.column("id", sa.Uuid()),
                    sa.column("name"),
                    sa.column("version"),
                    sa.column("created_at", when),
                    sa.column("updated_at", when),
                )
            ),
            {"id": album_id, "name": "Holiday", "version": 3, **stamps},
        )
        conn.execute(
            sa.insert(
                sa.table(
                    "photo",
                    sa.column("id", sa.Uuid()),
                    sa.column("origin_album_id", sa.Uuid()),
                    sa.column("scanned_at", when),
                    sa.column("visible"),
                    sa.column("version"),
                    sa.column("created_at", when),
                    sa.column("updated_at", when),
                )
            ),
            {
                "id": photo_id,
                "origin_album_id": album_id,
                "scanned_at": NOW,
                "visible": True,
                "version": 2,
                **stamps,
            },
        )
        conn.execute(
            sa.insert(
                sa.table(
                    "source_file",
                    sa.column("id", sa.Uuid()),
                    *(sa.column(n) for n in ("channel", "original_name", "state")),
                    *(sa.column(n) for n in ("stable_passes", "added_back")),
                    *(sa.column(n, when) for n in ("first_seen_at", "last_change_at")),
                    sa.column("created_at", when),
                    sa.column("updated_at", when),
                )
            ),
            {
                "id": source_id,
                "channel": "upload",
                "original_name": "a.jpg",
                "state": "imported",
                "stable_passes": 0,
                "added_back": False,
                "first_seen_at": NOW,
                "last_change_at": NOW,
                **stamps,
            },
        )
        conn.execute(
            sa.insert(
                sa.table(
                    "photo_side",
                    sa.column("id", sa.Uuid()),
                    sa.column("source_file_id", sa.Uuid()),
                    sa.column("photo_id", sa.Uuid()),
                    *(sa.column(n) for n in ("page_index", "kind", "width", "height")),
                    *(sa.column(n) for n in ("rotation", "crop_origin", "edit_version")),
                    sa.column("created_at", when),
                    sa.column("updated_at", when),
                )
            ),
            {
                "id": side_id,
                "source_file_id": source_id,
                "photo_id": photo_id,
                "page_index": 0,
                "kind": "front",
                "width": 10,
                "height": 10,
                "rotation": 0,
                "crop_origin": "none",
                "edit_version": 0,
                **stamps,
            },
        )
        album = sa.table(
            "album", sa.column("id", sa.Uuid()), sa.column("envelope_side_id", sa.Uuid())
        )
        conn.execute(
            sa.update(album).where(album.c.id == album_id).values(envelope_side_id=side_id)
        )

    migrate(settings.database_url)
    with engine.connect() as conn:
        photo_row = conn.execute(
            sa.text("SELECT version, visible, date_approximate, date_value FROM photo")
        ).one()
        album_row = conn.execute(
            sa.text("SELECT version, envelope_side_id, cover_side_id, period_start FROM album")
        ).one()
        sides = conn.execute(sa.text("SELECT count(*) FROM photo_side")).scalar_one()
    assert tuple(photo_row) == (2, True, False, None)
    assert (album_row[0], uuid.UUID(str(album_row[1])), album_row[2]) == (3, side_id, None)
    assert sides == 1

    command.downgrade(config, "0004")
    inspector = inspect(engine)
    assert not {"tag", "photo_tag", "change_log"} & set(inspector.get_table_names())
    assert {c["name"] for c in inspector.get_columns("photo")} == {
        "id",
        "origin_album_id",
        "scanned_at",
        "visible",
        "version",
        "deleted_at",
        "deleted_by",
        "created_at",
        "updated_at",
    }
    assert {c["name"] for c in inspector.get_columns("album")} == {
        "id",
        "name",
        "envelope_side_id",
        "version",
        "created_at",
        "updated_at",
    }
    assert "ix_photo_deleted_at_visible_date_value" not in {
        i["name"] for i in inspector.get_indexes("photo")
    }
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version FROM album")).scalar_one() == 3
        assert conn.execute(sa.text("SELECT count(*) FROM photo")).scalar_one() == 1
    migrate(settings.database_url)
