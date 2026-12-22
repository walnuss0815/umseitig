import datetime as dt
import hashlib
import io
import logging
import struct
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageCms, ImageStat, JpegImagePlugin
from sqlalchemy.orm import Session

from tests.exporthelpers import add_scanner_exif, exiftool, make_image, read_tags, seed_photo
from umseitig.config import Settings
from umseitig.export import metadata
from umseitig.export.build import build_export_file
from umseitig.export.errors import ExportError
from umseitig.export.metadata import ExifTool
from umseitig.export.render import SRGB_ICC
from umseitig.export.template import DEFAULT_TEMPLATE, render_description
from umseitig.models import Photo, PhotoSide, SourceFile
from umseitig.storage.formats import open_side_image, to_srgb
from umseitig.storage.previews import apply_edits

PIXELS = 200_000_000
NOON = dt.datetime(1974, 6, 1, 12)
ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
DATE_NAMES = ("DateTimeOriginal", "CreateDate", "ModifyDate", "DateTimeDigitized", "GPSDateStamp")


def build(db: Session, settings: Settings, photo: Photo, **kwargs: Any) -> Path:
    kwargs.setdefault("language", "de")
    kwargs.setdefault("template", DEFAULT_TEMPLATE)
    built = build_export_file(db, settings, photo, **kwargs)
    assert built.path.parent == settings.data_dir / "tmp"
    return built.path


def names(tags: dict[str, Any], *wanted: str) -> list[str]:
    return [key for key in tags if key.split(":")[-1] in wanted]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_metadata_read_back(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=NOON,
        date_precision="season",
        date_approximate=True,
        own_description="Größe: Äpfel, Öl & Füße ß",
        back_text="Tante Müller\nmit Hündin",
        caption="Ein Bild",
        place_name="Köln",
        latitude=-33.5,
        longitude=-70.25,
        tags=("Opa/Öl", "Urlaub 1974", "1974"),
    )
    path = build(db, settings, photo)
    tags = read_tags(path)
    expected = render_description(photo, DEFAULT_TEMPLATE, "de")
    assert all(letter in expected for letter in "äöüßÄ")
    assert tags["ExifIFD:DateTimeOriginal"] == "1974:06:01 12:00:00"
    assert tags["ExifIFD:CreateDate"] == "1974:06:01 12:00:00"
    assert tags["IFD0:ImageDescription"] == expected
    assert tags["XMP-dc:Description"] == expected
    wanted = {"Opa/Öl", "Urlaub 1974", "1974"}
    assert {str(t) for t in tags["XMP-digiKam:TagsList"]} == wanted
    assert {str(t) for t in tags["XMP-dc:Subject"]} == wanted
    assert tags["GPS:GPSLatitude"] == pytest.approx(33.5)
    assert tags["GPS:GPSLatitudeRef"] == "S"
    assert tags["GPS:GPSLongitude"] == pytest.approx(70.25)
    assert tags["GPS:GPSLongitudeRef"] == "W"
    assert tags["XMP-photoshop:City"] == "Köln"
    assert names(tags, "ModifyDate") == []


def test_a_part_of_day_writes_its_hour(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 19),
        date_precision="part_of_day",
    )
    tags = read_tags(build(db, settings, photo))
    assert tags["ExifIFD:DateTimeOriginal"] == "1974:06:14 19:00:00"


def test_a_session_writes_the_same_bytes_as_single_runs(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(
        db, settings, make_image(tmp_path / "a.jpg"), rotation=90, caption="c", tags=("x",)
    )
    single = build_export_file(db, settings, photo, language="en", template=DEFAULT_TEMPLATE)
    with ExifTool(settings.exiftool) as tool:
        kept = build_export_file(
            db, settings, photo, language="en", template=DEFAULT_TEMPLATE, exiftool=tool
        )
    assert kept.sha256 == single.sha256


def test_northern_eastern_refs(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), latitude=47.5, longitude=11.1)
    tags = read_tags(build(db, settings, photo))
    assert (tags["GPS:GPSLatitudeRef"], tags["GPS:GPSLongitudeRef"]) == ("N", "E")
    assert "XMP-photoshop:City" not in tags


def test_one_tag_and_numeric_tag(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), tags=("1974",))
    tags = read_tags(build(db, settings, photo))
    assert str(tags["XMP-dc:Subject"]) == "1974"


def test_extra_tags_are_added_once(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), tags=("Opa",))
    path = build(db, settings, photo, extra_tags=("Datum unbekannt", "Opa"))
    assert read_tags(path)["XMP-digiKam:TagsList"] == ["Opa", "Datum unbekannt"]


@pytest.mark.parametrize("rotation", [0, 90])
def test_undated_scanner_file_carries_no_date_gps_or_thumbnail(
    db: Session, settings: Settings, tmp_path: Path, rotation: int
) -> None:
    scan = add_scanner_exif(make_image(tmp_path / "scan.jpg"))
    photo = seed_photo(db, settings, scan, rotation=rotation, caption="c")
    path = build(db, settings, photo)
    tags = read_tags(path)
    assert names(tags, *DATE_NAMES, "GPSTimeStamp", "GPSLatitude", "GPSLongitude") == []
    assert [k for k in tags if k.split(":")[-1].startswith(("Thumbnail", "Preview"))] == []
    assert names(tags, "Make", "Model", "Software") == []
    assert "IFD1" not in {k.split(":")[0] for k in tags}
    assert tags["IFD0:ImageDescription"] == "c"


def test_dated_scanner_file_gets_the_photo_date_only(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    scan = add_scanner_exif(make_image(tmp_path / "scan.jpg"))
    photo = seed_photo(db, settings, scan, date_value=NOON, date_precision="day")
    tags = read_tags(build(db, settings, photo))
    assert sorted(names(tags, *DATE_NAMES)) == ["ExifIFD:CreateDate", "ExifIFD:DateTimeOriginal"]
    assert tags["ExifIFD:DateTimeOriginal"] == "1974:06:01 12:00:00"
    assert names(tags, "GPSLatitude") == []


def test_lossless_copy(db: Session, settings: Settings, tmp_path: Path) -> None:
    scan = add_scanner_exif(make_image(tmp_path / "scan.jpg"), orientation=6)
    before = sha(scan)
    photo = seed_photo(db, settings, scan, caption="c")
    path = build(db, settings, photo)
    assert read_tags(path)["IFD0:Orientation"] == 6
    original, final = scan.read_bytes(), path.read_bytes()
    assert final[final.rfind(b"\xff\xda") :] == original[original.rfind(b"\xff\xda") :]
    with Image.open(scan) as a, Image.open(path) as b:
        assert a.size == b.size
        assert ImageChops.difference(a, b).getbbox() is None
    assert sha(scan) == before


def test_lossless_copy_keeps_the_icc_profile(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    source = tmp_path / "icc.jpg"
    with Image.open(make_image(tmp_path / "plain.jpg")) as image:
        image.save(source, icc_profile=ICC)
    photo = seed_photo(db, settings, source)
    with Image.open(build(db, settings, photo)) as final:
        assert final.info["icc_profile"] == ICC


def test_reencode_matches_preview_geometry(db: Session, settings: Settings, tmp_path: Path) -> None:
    raw = make_image(tmp_path / "scan.jpg", (300, 200))
    add_scanner_exif(raw, orientation=6)  # raw pixels are landscape, upright is 200 x 300
    crop = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.7], [0.1, 0.7]]
    photo = seed_photo(db, settings, raw, rotation=90, crop=crop)
    path = build(db, settings, photo)
    upright = open_side_image(stored_path(db, settings, photo), "image/jpeg", 0, max_pixels=PIXELS)
    expected = apply_edits(to_srgb(upright), 90, crop)
    assert expected.size == (180, 160)
    with Image.open(path) as final:
        assert final.format == "JPEG"
        assert final.size == expected.size
        assert JpegImagePlugin.get_sampling(final) == 0
        assert final.info["icc_profile"] == SRGB_ICC
        assert "exif" not in final.info or "Orientation" not in str(final.getexif())
        difference = ImageChops.difference(final.convert("RGB"), expected)
        assert max(ImageStat.Stat(difference).mean) < 4
    assert "IFD0:Orientation" not in read_tags(path)


def _front(db: Session, photo: Photo) -> PhotoSide:
    return db.query(PhotoSide).filter_by(photo_id=photo.id, kind="front").one()


def stored_path(db: Session, settings: Settings, photo: Photo) -> Path:
    source = db.get_one(SourceFile, _front(db, photo).source_file_id)
    return settings.data_dir / str(source.stored_relpath)


def test_png_is_encoded_as_jpeg(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.png"), caption="c")
    with Image.open(build(db, settings, photo)) as final:
        assert final.format == "JPEG"
        assert final.size == (200, 100)


def test_original_never_changes(db: Session, settings: Settings, tmp_path: Path) -> None:
    for rotation in (0, 180):
        scan = add_scanner_exif(make_image(tmp_path / f"scan{rotation}.jpg"))
        photo = seed_photo(db, settings, scan, rotation=rotation, caption="c")
        stored = stored_path(db, settings, photo)
        before = (sha(stored), stored.stat().st_mtime_ns)
        build(db, settings, photo)
        assert (sha(stored), stored.stat().st_mtime_ns) == before


def test_only_the_front_is_used(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "front.jpg", (200, 100)))
    back = seed_photo(db, settings, make_image(tmp_path / "back.jpg", (50, 50)))
    back_side = _front(db, back)
    back_side.kind, back_side.photo_id = "back", photo.id
    db.commit()
    with Image.open(build(db, settings, photo)) as final:
        assert final.size == (200, 100)


def test_result_describes_the_file(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), caption="c")
    built = build_export_file(db, settings, photo, language="en", template=DEFAULT_TEMPLATE)
    data = built.path.read_bytes()
    assert built.size == len(data)
    assert built.sha256 == hashlib.sha256(data).hexdigest()
    assert built.sha1 == hashlib.sha1(data, usedforsecurity=False).hexdigest()


def test_builds_are_deterministic(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), rotation=90, caption="c")
    first = build_export_file(db, settings, photo, language="en", template=DEFAULT_TEMPLATE)
    second = build_export_file(db, settings, photo, language="en", template=DEFAULT_TEMPLATE)
    assert first.sha256 == second.sha256
    assert first.path != second.path


def test_missing_exiftool_is_reported(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    broken = settings.model_copy(update={"exiftool": str(tmp_path / "no-such-exiftool")})
    with pytest.raises(ExportError) as error:
        build(db, broken, photo)
    assert error.value.code == "exiftool_missing"
    assert list((settings.data_dir / "tmp").iterdir()) == []


def test_a_failed_read_back_is_an_error(
    db: Session, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), caption="c")
    real = metadata.read_back

    def wrong(exiftool: str, path: Path) -> dict[str, Any]:
        tags = real(exiftool, path)
        tags["IFD0:ImageDescription"] = "something else"
        return tags

    monkeypatch.setattr(metadata, "read_back", wrong)
    with pytest.raises(ExportError) as error:
        build(db, settings, photo)
    assert error.value.code == "metadata_check_failed"
    assert list((settings.data_dir / "tmp").iterdir()) == []


def test_leftover_date_fails_the_check(
    db: Session, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    real = metadata.read_back

    def leaking(exiftool: str, path: Path) -> dict[str, Any]:
        return {**real(exiftool, path), "ExifIFD:DateTimeOriginal": "2024:01:02 03:04:05"}

    monkeypatch.setattr(metadata, "read_back", leaking)
    with pytest.raises(ExportError, match="metadata_check_failed"):
        build(db, settings, photo)


def test_unreadable_source_is_an_error(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    stored = stored_path(db, settings, photo)
    stored.chmod(0o644)
    stored.unlink()
    with pytest.raises(ExportError) as error:
        build(db, settings, photo)
    assert error.value.code == "source_missing"
    assert list((settings.data_dir / "tmp").iterdir()) == []


def text_of(path: Path, tag: str) -> str:
    return exiftool("-s3", "-n", tag, path).rstrip("\n")


@pytest.mark.parametrize("text", ["1.50", "1e3", "-0", "true", "0042", "null"])
def test_values_that_look_like_numbers_or_booleans_read_back(
    db: Session, settings: Settings, tmp_path: Path, text: str
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), caption=text, tags=(text,))
    path = build(db, settings, photo)
    assert text_of(path, "-IFD0:ImageDescription") == text
    assert text_of(path, "-XMP-dc:Description") == text
    assert text_of(path, "-XMP-digiKam:TagsList") == text


def test_control_characters_are_dropped(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        caption="a\x0bb\x01c\x7f\nd\te",
        place_name="K\x0cöln",
        latitude=1.5,
        longitude=2.5,
        tags=("t\x0bx", "\x01", "ty"),
    )
    path = build(db, settings, photo)
    tags = read_tags(path)
    assert tags["IFD0:ImageDescription"] == "abc\nd\te"
    assert tags["XMP-photoshop:City"] == "Köln"
    assert tags["XMP-digiKam:TagsList"] == ["tx", "ty"]


def test_the_embedded_srgb_profile_has_a_fixed_date() -> None:
    assert SRGB_ICC[24:36] == struct.pack(">6H", 2024, 1, 1, 0, 0, 0)
    assert ImageCms.ImageCmsProfile(io.BytesIO(SRGB_ICC))


def test_the_bytes_do_not_name_the_exiftool_version(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), caption="c")
    tags = read_tags(build(db, settings, photo))
    assert names(tags, "XMPToolkit") == []
    assert tags["XMP-dc:Description"] == "c"


def test_the_copy_keeps_orientation_color_space_and_interoperability(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    scan = make_image(tmp_path / "scan.jpg")
    exiftool("-overwrite_original", "-Orientation#=3", "-ColorSpace#=1", "-InteropIndex=R98", scan)
    photo = seed_photo(db, settings, scan, caption="c")
    tags = read_tags(build(db, settings, photo))
    assert tags["IFD0:Orientation"] == 3
    assert tags["ExifIFD:ColorSpace"] == 1
    assert tags["InteropIFD:InteropIndex"] == "R98"


def fake_exiftool(tmp_path: Path, script: str) -> str:
    path = tmp_path / "fake-exiftool"
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)
    return str(path)


def test_an_exiftool_failure_is_logged(
    db: Session, settings: Settings, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    broken = settings.model_copy(
        update={"exiftool": fake_exiftool(tmp_path, "echo boom >&2; exit 1")}
    )
    with caplog.at_level(logging.ERROR), pytest.raises(ExportError) as error:
        build(db, broken, photo)
    assert error.value.code == "exiftool_failed"
    assert "boom" in caplog.text
    assert list((settings.data_dir / "tmp").iterdir()) == []


def test_exiftool_leftovers_are_removed(db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    script = 'touch "$(tail -n 1 "$2")_exiftool_tmp"; exit 1'
    broken = settings.model_copy(update={"exiftool": fake_exiftool(tmp_path, script)})
    with pytest.raises(ExportError):
        build(db, broken, photo)
    assert list((settings.data_dir / "tmp").iterdir()) == []
