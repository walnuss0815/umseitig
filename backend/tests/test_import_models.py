import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import _config, migrate
from umseitig.models import ImportSession, Photo, PhotoSide, SourceFile, User


def make_session(user: User, state: str = "active", kind: str = "folder") -> ImportSession:
    return ImportSession(
        user_id=user.id, kind=kind, pairing_mode="two_page", expects_envelope=False, state=state
    )


def make_source(db: Session) -> SourceFile:
    source = SourceFile(channel="upload", original_name="a.jpg", state="imported")
    db.add(source)
    db.flush()
    return source


def make_side(source: SourceFile, page_index: int = 0, **kwargs: object) -> PhotoSide:
    fields: dict[str, object] = {
        "source_file_id": source.id,
        "page_index": page_index,
        "kind": "pending",
        "width": 10,
        "height": 10,
    }
    return PhotoSide(**{**fields, **kwargs})


def test_one_open_folder_session_per_user(db: Session, make_user: Callable[..., User]) -> None:
    user = make_user("editor")
    db.add(make_session(user))
    db.flush()
    db.add(make_session(user, "stopping", "upload"))
    db.add(make_session(user, "checking"))
    db.add(make_session(user, "closed"))
    db.flush()
    db.add(make_session(user))
    with pytest.raises(IntegrityError):
        db.flush()


def test_front_needs_photo(db: Session) -> None:
    db.add(make_side(make_source(db), kind="front"))
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.parametrize("kind", ["envelope", "pending"])
def test_envelope_and_pending_have_no_photo(db: Session, kind: str) -> None:
    photo = Photo()
    db.add(photo)
    db.flush()
    db.add(make_side(make_source(db), kind=kind, photo_id=photo.id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_one_front_and_one_back_per_photo(db: Session) -> None:
    source = make_source(db)
    photo = Photo()
    db.add(photo)
    db.flush()
    db.add(make_side(source, 0, kind="front", photo_id=photo.id))
    db.add(make_side(source, 1, kind="back", photo_id=photo.id))
    db.flush()
    db.add(make_side(source, 2, kind="front", photo_id=photo.id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_one_side_per_page(db: Session) -> None:
    source = make_source(db)
    db.add(make_side(source, 0))
    db.flush()
    db.add(make_side(source, 0))
    with pytest.raises(IntegrityError):
        db.flush()


def test_defaults(db: Session) -> None:
    source = make_source(db)
    side = make_side(source)
    photo = Photo()
    db.add_all([side, photo])
    db.commit()
    assert isinstance(photo.id, uuid.UUID)
    assert (photo.visible, photo.version, photo.scanned_at.tzinfo is not None) == (False, 1, True)
    assert (side.rotation, side.crop_origin, side.edit_version) == (0, "none", 0)
    assert source.stable_passes == 0


def test_load_pause_setting(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings.load_pause_seconds == 60
    monkeypatch.setenv("UMSEITIG_LOAD_PAUSE_SECONDS", "90")
    assert Settings(secret_key="t" * 32).load_pause_seconds == 90


def test_downgrade_and_upgrade_again(settings: Settings, engine: Engine) -> None:
    command.downgrade(_config(settings.database_url), "0001")
    assert "album" not in inspect(engine).get_table_names()
    migrate(settings.database_url)
    assert "photo_side" in inspect(engine).get_table_names()


def test_added_back_is_backfilled(
    settings: Settings, engine: Engine, db: Session, make_user: Callable[..., User]
) -> None:
    user_id = make_user("editor").id
    db.rollback()  # an open read lock on "user" would block the migrations that drop tables
    config = _config(settings.database_url)
    command.downgrade(config, "0002")
    assert "added_back" not in {c["name"] for c in inspect(engine).get_columns("source_file")}

    when = sa.DateTime(timezone=True)
    session = sa.table(
        "import_session",
        *(sa.column(n, sa.Uuid()) for n in ("id", "user_id")),
        *(sa.column(n) for n in ("kind", "pairing_mode", "state")),
        sa.column("expects_envelope", sa.Boolean()),
        *(sa.column(n, when) for n in ("started_at", "created_at", "updated_at")),
    )
    load = sa.table(
        "import_load",
        sa.column("session_id", sa.Uuid()),
        sa.column("number", sa.Integer()),
        *(sa.column(n, when) for n in ("closed_at", "created_at")),
    )
    file = sa.table(
        "source_file",
        *(sa.column(n, sa.Uuid()) for n in ("id", "session_id")),
        sa.column("load_number", sa.Integer()),
        sa.column("stable_passes", sa.Integer()),
        *(sa.column(n) for n in ("channel", "original_name", "state")),
        *(sa.column(n, when) for n in ("first_seen_at", "last_change_at", "created_at")),
        sa.column("updated_at", when),
    )
    side = sa.table(
        "photo_side",
        *(sa.column(n, sa.Uuid()) for n in ("id", "source_file_id")),
        *(sa.column(n, sa.Integer()) for n in ("page_index", "width", "height")),
        *(sa.column(n, sa.Integer()) for n in ("rotation", "edit_version")),
        *(sa.column(n) for n in ("kind", "crop_origin")),
        *(sa.column(n, when) for n in ("created_at", "updated_at")),
    )
    t0 = dt.datetime(2026, 1, 1, 12, tzinfo=dt.UTC)
    closed = t0 + dt.timedelta(minutes=5)
    after = closed + dt.timedelta(minutes=5)
    sid = uuid.uuid4()

    def row(name: str, number: int | None, created: dt.datetime, in_session: bool = True) -> Any:
        return {
            "id": uuid.uuid4(),
            "session_id": sid if in_session else None,
            "load_number": number,
            "stable_passes": 0,
            "channel": "folder",
            "original_name": name,
            "state": "imported",
            "first_seen_at": created,
            "last_change_at": created,
            "created_at": created,
            "updated_at": created,
        }

    with engine.begin() as conn:
        conn.execute(
            sa.insert(session),
            {
                "id": sid,
                "user_id": user_id,
                "kind": "folder",
                "pairing_mode": "two_page",
                "state": "checking",
                "expects_envelope": False,
                "started_at": t0,
                "created_at": t0,
                "updated_at": t0,
            },
        )
        conn.execute(
            sa.insert(load),
            [
                {"session_id": sid, "number": 1, "closed_at": closed, "created_at": t0},
                {"session_id": sid, "number": 2, "closed_at": None, "created_at": t0},
            ],
        )
        files = [
            row("scan", 1, t0),
            row("added", 1, after),
            row("open-load", 2, after),
            row("loose", None, after, in_session=False),
        ]
        conn.execute(sa.insert(file), files)
        # a row pointing at source_file makes the table rebuild of the downgrade hit the foreign key
        conn.execute(
            sa.insert(side),
            {
                "id": uuid.uuid4(),
                "source_file_id": files[0]["id"],
                "page_index": 0,
                "width": 10,
                "height": 10,
                "rotation": 0,
                "edit_version": 0,
                "kind": "pending",
                "crop_origin": "none",
                "created_at": t0,
                "updated_at": t0,
            },
        )

    def marked() -> dict[str, bool]:
        with engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT original_name, added_back FROM source_file"))
            return {name: bool(flag) for name, flag in rows}

    migrate(settings.database_url)
    expected = {"scan": False, "added": True, "open-load": False, "loose": False}
    assert marked() == expected

    command.downgrade(config, "0002")
    assert "added_back" not in {c["name"] for c in inspect(engine).get_columns("source_file")}
    migrate(settings.database_url)
    assert marked() == expected


def test_error_code_is_backfilled(
    settings: Settings, engine: Engine, make_user: Callable[..., User]
) -> None:
    make_user("editor")
    config = _config(settings.database_url)
    command.downgrade(config, "0003")
    assert "error_code" not in {c["name"] for c in inspect(engine).get_columns("source_file")}
    errors = {
        "heic": "HEIC is not supported yet",
        "gone": "file disappeared",
        "late": "import failed repeatedly",
        "odd": "ValueError: something raw",
        "fine": None,
    }
    when = sa.DateTime(timezone=True)
    file = sa.table(
        "source_file",
        sa.column("id", sa.Uuid()),
        sa.column("stable_passes", sa.Integer()),
        sa.column("added_back", sa.Boolean()),
        *(sa.column(n) for n in ("channel", "original_name", "state", "error")),
        *(sa.column(n, when) for n in ("first_seen_at", "last_change_at", "created_at")),
        sa.column("updated_at", when),
    )
    now = dt.datetime(2026, 1, 1, 12, tzinfo=dt.UTC)
    with engine.begin() as conn:
        conn.execute(
            sa.insert(file),
            [
                {
                    "id": uuid.uuid4(),
                    "stable_passes": 0,
                    "added_back": False,
                    "channel": "folder",
                    "original_name": name,
                    "state": "failed",
                    "error": error,
                    "first_seen_at": now,
                    "last_change_at": now,
                    "created_at": now,
                    "updated_at": now,
                }
                for name, error in errors.items()
            ],
        )
    migrate(settings.database_url)
    with engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT original_name, error_code FROM source_file")).all()
    assert dict(rows) == {
        "heic": "heic_unsupported",
        "gone": "disappeared",
        "late": "import_failed_repeatedly",
        "odd": "unreadable",
        "fine": None,
    }
