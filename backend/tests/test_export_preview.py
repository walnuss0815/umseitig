import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.exporthelpers import make_image, read_tags, seed_photo
from umseitig.config import Settings
from umseitig.export.build import build_export_file
from umseitig.export.settings import get_template
from umseitig.models import Album, AlbumPhoto, ExportTarget, Photo, SourceFile

URL = "https://immich.lan"


@pytest.fixture
def editor(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def preview(editor: TestClient, photo: Photo) -> Any:
    return editor.get(f"/api/v1/photos/{photo.id}/export-preview")


def add_target(db: Session, name: str, kind: str, **settings: Any) -> ExportTarget:
    row = ExportTarget(name=name, type=kind, settings=settings, enabled=settings.pop("on", True))
    db.add(row)
    db.commit()
    return row


def file_in_album(db: Session, photo: Photo, name: str) -> None:
    album = Album(name=name)
    db.add(album)
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    db.commit()


def test_preview_matches_a_real_export(
    editor: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 19),
        date_precision="part_of_day",
        own_description="Am See\nmit Öl",
        caption="c",
        place_name="Köln",
        latitude=-33.5,
        longitude=-70.25,
        tags=("Urlaub", "1974"),
    )
    tags = preview(editor, photo).json()["tags"]
    built = build_export_file(db, settings, photo, language="de", template=get_template(db))
    by_name: dict[str, list[str]] = {}
    for key, value in read_tags(built.path).items():
        values = value if isinstance(value, list) else [value]
        by_name.setdefault(key.split(":")[-1], []).extend(str(v) for v in values)
    for t in tags:
        name = t["tag"].split(":")[-1]
        if name in ("GPSLatitude", "GPSLongitude"):
            assert abs(float(by_name[name][0]) - float(t["value"])) < 1e-5
        else:
            assert t["value"] in by_name[name], name
    shown = {t["tag"].split(":")[-1] for t in tags}
    assert {"DateTimeOriginal", "ImageDescription", "Subject", "GPSLatitude", "City"} <= shown
    assert ("EXIF:DateTimeOriginal", "1974:06:14 19:00:00") in [
        (t["tag"], t["value"]) for t in tags
    ]


def test_file_name_per_enabled_target(
    editor: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 12),
        date_precision="day",
    )
    file_in_album(db, photo, "Urlaub")
    add_target(db, "A", "folder", pattern="{date}_{number}.jpg")
    add_target(db, "B", "folder", pattern="{album}_{number}.jpg")
    add_target(db, "C", "folder", pattern="{date}_{number}.jpg", on=False)
    targets = preview(editor, photo).json()["targets"]
    assert sorted((t["name"], t["folder"], t["file_name"]) for t in targets) == [
        ("A", "Urlaub", "1974-06-14_001.jpg"),
        ("B", "Urlaub", "Urlaub_001.jpg"),
    ]
    assert all(t["file_created_at"] is None and t["extra_keywords"] == [] for t in targets)


def test_an_album_with_a_slash_is_named_like_the_export_names_it(
    editor: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 12),
        date_precision="day",
    )
    file_in_album(db, photo, "Ferien/Italien")
    add_target(db, "A", "folder", pattern="{album}_{number}.jpg")
    add_target(db, "I", "immich", url=URL)
    targets = {t["name"]: t for t in preview(editor, photo).json()["targets"]}
    assert (targets["A"]["folder"], targets["A"]["file_name"]) == (
        "Ferien_Italien",
        "Ferien_Italien_001.jpg",
    )
    assert targets["I"]["folder"] == "Ferien_Italien"


def test_immich_dates_and_date_unknown(
    editor: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    add_target(db, "Immich", "immich", url=URL)
    (target,) = preview(editor, photo).json()["targets"]
    scanned = photo.scanned_at
    stamp = scanned.replace(tzinfo=scanned.tzinfo or dt.UTC).isoformat()
    assert (target["file_created_at"], target["file_modified_at"]) == (stamp, stamp)
    assert target["extra_keywords"] == ["Datum unbekannt"]
    assert target["folder"] is None  # Immich files only what has an album


def test_immich_folder_is_the_album(
    editor: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 12),
        date_precision="day",
    )
    file_in_album(db, photo, "Urlaub")
    add_target(db, "Immich", "immich", url=URL)
    (target,) = preview(editor, photo).json()["targets"]
    assert (target["folder"], target["extra_keywords"]) == ("Urlaub", [])


def test_date_fields(editor: TestClient, db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 19),
        date_precision="part_of_day",
        date_approximate=True,
    )
    body = preview(editor, photo).json()
    assert (body["date_precision"], body["date_approximate"]) == ("part_of_day", True)
    assert body["scanned_at"] is not None


def test_a_missing_source_is_409(
    editor: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    source = db.scalars(select(SourceFile)).one()
    stored = settings.data_dir / str(source.stored_relpath)
    stored.chmod(0o644)
    stored.unlink()
    response = preview(editor, photo)
    assert (response.status_code, response.json()) == (409, {"detail": "source_missing"})
