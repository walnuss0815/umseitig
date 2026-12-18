import uuid
from collections.abc import Callable

import pytest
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
