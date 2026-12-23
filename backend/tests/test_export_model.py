import datetime as dt
import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import _config, migrate
from umseitig.models import ExportItem, ExportRun, ExportTarget, Photo

NOW = dt.datetime(2026, 1, 1, 12, tzinfo=dt.UTC)


def make_target(db: Session, **fields: Any) -> ExportTarget:
    target = ExportTarget(**{"name": "Folder", "type": "folder", "settings": {}, **fields})
    db.add(target)
    db.flush()
    return target


def make_run(db: Session, **fields: Any) -> ExportRun:
    target = fields.pop("target", None) or make_target(db)
    run = ExportRun(
        **{"target_id": target.id, "template": "{caption}", "content_language": "de", **fields}
    )
    db.add(run)
    db.flush()
    return run


def make_item(run: ExportRun, photo_id: uuid.UUID | None = None, **fields: Any) -> ExportItem:
    return ExportItem(
        **{"run_id": run.id, "photo_id": photo_id or uuid.uuid4(), "photo_version": 1, **fields}
    )


def test_alembic_has_a_single_head() -> None:
    script = ScriptDirectory.from_config(_config())
    assert script.get_heads() == ["0012"]


def test_defaults(db: Session) -> None:
    target = make_target(db)
    run = make_run(db, target=target)
    item = make_item(run)
    db.add(item)
    db.commit()
    db.refresh(target)
    db.refresh(run)
    db.refresh(item)
    assert (target.enabled, target.secret, target.created_at.tzinfo is not None) == (
        True,
        None,
        True,
    )
    assert (run.state, run.started_by, run.album_id, run.finished_at) == (
        "waiting",
        None,
        None,
        None,
    )
    assert run.started_at.tzinfo is not None
    assert (item.state, item.attempts, item.file_sha256, item.file_sha1) == (
        "waiting",
        0,
        None,
        None,
    )


def test_target_keeps_json_settings_and_secret_bytes(db: Session) -> None:
    make_target(db, type="immich", settings={"url": "https://i.example"}, secret=b"\x00token")
    db.commit()
    db.expire_all()
    target = db.query(ExportTarget).one()
    assert (target.settings, target.secret) == ({"url": "https://i.example"}, b"\x00token")


def test_target_names_are_unique(db: Session) -> None:
    make_target(db, name="A")
    db.add(ExportTarget(name="A", type="immich", settings={}))
    with pytest.raises(IntegrityError):
        db.flush()


def test_target_type_is_checked(db: Session) -> None:
    with pytest.raises(IntegrityError):
        make_target(db, type="s3")


@pytest.mark.parametrize(("field", "value"), [("state", "paused"), ("content_language", "fr")])
def test_run_checks(db: Session, field: str, value: str) -> None:
    with pytest.raises(IntegrityError):
        make_run(db, **{field: value})


def test_item_state_is_checked(db: Session) -> None:
    db.add(make_item(make_run(db), state="lost"))
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.parametrize("state", ["waiting", "sent", "done", "already_there", "skipped", "failed"])
def test_every_item_state_is_accepted(db: Session, state: str) -> None:
    db.add(make_item(make_run(db), state=state))
    db.flush()


@pytest.mark.parametrize("state", ["waiting", "running", "done", "failed"])
def test_every_run_state_is_accepted(db: Session, state: str) -> None:
    make_run(db, state=state)


def test_item_is_unique_per_run_and_photo(db: Session) -> None:
    run = make_run(db)
    photo_id = uuid.uuid4()
    db.add(make_item(run, photo_id))
    db.flush()
    db.add(make_item(run, photo_id))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_run_needs_an_existing_target(db: Session) -> None:
    db.add(ExportRun(target_id=uuid.uuid4(), template="", content_language="de"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_item_survives_the_purge_of_its_photo(db: Session) -> None:
    photo = Photo()
    db.add(photo)
    db.flush()
    db.add(make_item(make_run(db), photo.id, state="done"))
    db.commit()
    db.delete(photo)
    db.commit()
    assert db.query(ExportItem).one().photo_id == photo.id


def test_item_index_and_tables(engine: Engine) -> None:
    names = inspect(engine)
    assert {"export_target", "export_run", "export_item"} <= set(names.get_table_names())
    assert {(i["name"], tuple(i["column_names"])) for i in names.get_indexes("export_item")} == {
        ("ix_export_item_photo_id_state", ("photo_id", "state"))
    }
    assert [fk["referred_table"] for fk in names.get_foreign_keys("export_item")] == ["export_run"]


def test_upgrade_keeps_rows_and_downgrade_removes_the_export_tables(
    settings: Settings, engine: Engine
) -> None:
    config = _config(settings.database_url)
    command.downgrade(config, "0005")
    assert not {"export_target", "export_run", "export_item"} & set(
        inspect(engine).get_table_names()
    )
    photo_id = uuid.uuid4()
    when = sa.DateTime(timezone=True)
    with engine.begin() as conn:
        conn.execute(
            sa.insert(
                sa.table(
                    "photo",
                    sa.column("id", sa.Uuid()),
                    sa.column("scanned_at", when),
                    sa.column("visible"),
                    sa.column("version"),
                    sa.column("date_approximate"),
                    sa.column("created_at", when),
                    sa.column("updated_at", when),
                )
            ),
            {
                "id": photo_id,
                "scanned_at": NOW,
                "visible": True,
                "version": 4,
                "date_approximate": False,
                "created_at": NOW,
                "updated_at": NOW,
            },
        )

    migrate(settings.database_url)
    with Session(engine) as db:
        run = make_run(db)
        db.add(make_item(run, photo_id, state="done", file_sha1="a" * 40))
        db.commit()
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version FROM photo")).scalar_one() == 4

    command.downgrade(config, "0005")
    assert not {"export_target", "export_run", "export_item"} & set(
        inspect(engine).get_table_names()
    )
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM photo")).scalar_one() == 1
    migrate(settings.database_url)


def test_the_earlier_builds_are_a_nullable_list_and_the_downgrade_drops_them(
    settings: Settings, engine: Engine, db: Session
) -> None:
    run = make_run(db)
    first, second = uuid.uuid4(), uuid.uuid4()
    db.add_all(
        [
            make_item(run, first, file_sha1="b" * 40, earlier_sha1s=["a" * 40]),
            make_item(run, second, file_sha1="c" * 40),
        ]
    )
    db.commit()
    db.expire_all()
    assert db.get_one(ExportItem, (run.id, first)).earlier_sha1s == ["a" * 40]
    assert db.get_one(ExportItem, (run.id, second)).earlier_sha1s is None
    db.close()

    config = _config(settings.database_url)
    command.downgrade(config, "0011")
    assert "earlier_sha1s" not in {c["name"] for c in inspect(engine).get_columns("export_item")}
    with engine.connect() as conn:
        kept = conn.execute(sa.text("SELECT file_sha1 FROM export_item ORDER BY file_sha1"))
        assert [row[0] for row in kept] == ["b" * 40, "c" * 40]

    migrate(settings.database_url)
    assert "earlier_sha1s" in {c["name"] for c in inspect(engine).get_columns("export_item")}
    with engine.connect() as conn:
        left = conn.execute(sa.text("SELECT count(*) FROM export_item WHERE earlier_sha1s IS NULL"))
        assert left.scalar_one() == 2
