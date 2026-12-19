import datetime as dt
import uuid
from typing import Any

import pytest
from sqlalchemy.orm import Session

from tests.test_import_models import make_side, make_source
from umseitig.library.history import apply_field_value, field_value, log_change
from umseitig.models import Album, AlbumPhoto, ChangeLog, Photo, PhotoSide, Tag

CROP = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]


@pytest.fixture
def photo(db: Session) -> Photo:
    photo = Photo()
    db.add(photo)
    db.flush()
    source = make_source(db)
    db.add(make_side(source, 0, kind="front", photo_id=photo.id))
    db.add(make_side(source, 1, kind="back", photo_id=photo.id))
    db.flush()
    return photo


def side(db: Session, photo: Photo, kind: str) -> PhotoSide:
    return db.query(PhotoSide).filter_by(photo_id=photo.id, kind=kind).one()


def test_log_change_writes_a_row(db: Session, photo: Photo) -> None:
    batch = uuid.uuid4()
    log_change(db, photo.id, "caption", "old", "new", None, batch)
    db.flush()
    row = db.query(ChangeLog).one()
    assert (row.photo_id, row.field, row.old_value, row.new_value, row.batch_id) == (
        photo.id,
        "caption",
        "old",
        "new",
        batch,
    )


def test_log_change_skips_equal_values(db: Session, photo: Photo) -> None:
    log_change(db, photo.id, "date", {"value": None}, {"value": None}, None)
    db.flush()
    assert db.query(ChangeLog).count() == 0


def test_text_fields(db: Session, photo: Photo) -> None:
    assert field_value(photo, "caption") is None
    for field in ("own_description", "back_text", "back_names", "caption"):
        apply_field_value(photo, field, f"{field}\nline two")
        assert field_value(photo, field) == f"{field}\nline two"
        apply_field_value(photo, field, None)
        assert field_value(photo, field) is None


def test_date_round_trips(db: Session, photo: Photo) -> None:
    empty = field_value(photo, "date")
    assert empty == {"value": None, "precision": None, "approximate": False, "text": None}
    photo.date_value = dt.datetime(1974, 6, 1)
    photo.date_precision = "season"
    photo.date_approximate = True
    photo.date_text = "Sommer 74"
    dated = field_value(photo, "date")
    assert dated == {
        "value": "1974-06-01T00:00:00",
        "precision": "season",
        "approximate": True,
        "text": "Sommer 74",
    }
    apply_field_value(photo, "date", empty)
    assert field_value(photo, "date") == empty
    apply_field_value(photo, "date", dated)
    db.flush()  # the date constraint holds
    assert photo.date_value == dt.datetime(1974, 6, 1)
    assert field_value(photo, "date") == dated


def test_place_round_trips(db: Session, photo: Photo) -> None:
    place: dict[str, Any] = {"name": "Rome", "latitude": 41.9, "longitude": 12.5}
    apply_field_value(photo, "place", place)
    assert (photo.place_name, photo.latitude, photo.longitude) == ("Rome", 41.9, 12.5)
    assert field_value(photo, "place") == place
    apply_field_value(photo, "place", {"name": None, "latitude": None, "longitude": None})
    assert field_value(photo, "place") == {"name": None, "latitude": None, "longitude": None}


def test_tags_and_albums_are_sorted(db: Session, photo: Photo) -> None:
    photo.tags = [Tag(name="Zoo", name_key="zoo"), Tag(name="anna", name_key="anna")]
    albums = [Album(name="A"), Album(name="B")]
    db.add_all(albums)
    db.flush()
    for position, album in enumerate(albums):
        db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=position))
    db.flush()
    db.expire(photo)  # the relationship orders on load, not on assignment
    assert field_value(photo, "tags") == ["anna", "Zoo"]
    assert field_value(photo, "albums") == sorted(str(a.id) for a in albums)


@pytest.mark.parametrize("kind", ["front", "back"])
def test_rotation_and_crop_follow_their_side(db: Session, photo: Photo, kind: str) -> None:
    other = "back" if kind == "front" else "front"
    apply_field_value(photo, f"{kind}.rotation", 90)
    apply_field_value(photo, f"{kind}.crop", CROP)
    db.flush()
    assert (side(db, photo, kind).rotation, side(db, photo, kind).crop) == (90, CROP)
    assert field_value(photo, f"{kind}.rotation") == 90
    assert field_value(photo, f"{kind}.crop") == CROP
    assert (field_value(photo, f"{other}.rotation"), field_value(photo, f"{other}.crop")) == (
        0,
        None,
    )
    apply_field_value(photo, f"{kind}.crop", None)
    assert field_value(photo, f"{kind}.crop") is None


def test_missing_back(db: Session) -> None:
    photo = Photo()
    db.add(photo)
    db.flush()
    assert field_value(photo, "back.rotation") is None
    with pytest.raises(LookupError):
        apply_field_value(photo, "back.rotation", 90)


@pytest.mark.parametrize("field", ["nope", "front.caption"])
def test_unknown_fields_are_rejected(photo: Photo, field: str) -> None:
    with pytest.raises(ValueError, match="field"):
        field_value(photo, field)
    with pytest.raises(ValueError, match="field"):
        apply_field_value(photo, field, None)
