import json
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.models import Photo, PhotoSide, SourceFile, Tag
from umseitig.storage.originals import store_original

MAX = 300 * 1024 * 1024


def make_image(path: Path, size: tuple[int, int] = (200, 100)) -> Path:
    """A picture with a red block in the top-left corner, so turns and crops show."""
    image = Image.new("RGB", size, (30, 60, 200))
    ImageDraw.Draw(image).rectangle((0, 0, size[0] // 2, size[1] // 2), fill=(250, 30, 30))
    image.save(path, quality=92) if path.suffix == ".jpg" else image.save(path)
    return path


def exiftool(*args: str | Path) -> str:
    command = ["exiftool", *map(str, args)]  # noqa: S607
    result = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    return result.stdout


def add_scanner_exif(path: Path, *, orientation: int | None = None) -> Path:
    """What a scanner writes: dates, GPS, make, model and an EXIF thumbnail."""
    thumb = path.with_name("thumb.jpg")
    Image.new("RGB", (8, 4), (1, 2, 3)).save(thumb)
    args = [
        "-overwrite_original",
        "-DateTimeOriginal=2024:01:02 03:04:05",
        "-CreateDate=2024:01:02 03:04:05",
        "-ModifyDate=2024:01:02 03:04:05",
        "-Make=Epson",
        "-Model=ES-580W",
        "-Software=ScanApp",
        "-GPSLatitude=48.1",
        "-GPSLatitudeRef=N",
        "-GPSLongitude=11.5",
        "-GPSLongitudeRef=E",
        "-GPSDateStamp=2024:01:02",
        "-GPSTimeStamp=03:04:05",
        "-XMP-dc:Description=scanner text",
        f"-ThumbnailImage<={thumb}",
    ]
    if orientation:
        args.append(f"-Orientation#={orientation}")
    exiftool(*args, path)
    # the fixture is what it claims
    assert any(key.endswith("ThumbnailImage") for key in read_tags(path))
    return path


def read_tags(path: Path) -> dict[str, Any]:
    return json.loads(exiftool("-j", "-n", "-G1", path))[0]  # type: ignore[no-any-return]


def _stored_source(db: Session, settings: Settings, image: Path) -> SourceFile:
    stored = store_original(settings.data_dir, image, max_bytes=MAX)
    source = SourceFile(
        channel="upload",
        original_name=image.name,
        state="imported",
        stored_relpath=stored.relpath,
        media_type=stored.media_type,
        sha256=stored.sha256,
        size_bytes=stored.size,
    )
    db.add(source)
    db.flush()
    return source


def add_back(
    db: Session, settings: Settings, photo: Photo, image: Path, **fields: Any
) -> PhotoSide:
    source = _stored_source(db, settings, image)
    with Image.open(image) as opened:
        width, height = opened.size
    side = PhotoSide(
        source_file_id=source.id,
        page_index=0,
        kind="back",
        photo_id=photo.id,
        width=width,
        height=height,
        edit_version=1,
        **fields,
    )
    db.add(side)
    db.commit()
    return side


def seed_photo(
    db: Session,
    settings: Settings,
    image: Path,
    *,
    rotation: int = 0,
    crop: list[list[float]] | None = None,
    tags: tuple[str, ...] = (),
    **fields: Any,
) -> Photo:
    source = _stored_source(db, settings, image)
    photo = Photo(visible=True, **fields)
    db.add(photo)
    db.flush()
    with Image.open(image) as opened:
        width, height = opened.size
    db.add(
        PhotoSide(
            source_file_id=source.id,
            page_index=0,
            kind="front",
            photo_id=photo.id,
            width=width,
            height=height,
            rotation=rotation,
            crop=crop,
            edit_version=1,
        )
    )
    for name in tags:
        tag = Tag(name=name, name_key=name.casefold())
        db.add(tag)
        photo.tags.append(tag)
    db.commit()
    return photo
