import datetime as dt
import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.export.errors import ExportError
from umseitig.export.metadata import ExifTool, write_metadata
from umseitig.export.render import render_final
from umseitig.export.template import render_description
from umseitig.library.history import side_of
from umseitig.models import Photo, SourceFile
from umseitig.storage.child import DecodeTimeout, UnreadableFile


@dataclass(frozen=True)
class BuiltFile:
    path: Path
    sha256: str
    sha1: str
    size: int
    # of earlier tries of this item, newest first: their bytes may differ from these
    earlier_sha1: tuple[str, ...] = ()


def file_name(photo: Photo) -> str:
    day = photo.date_value
    stamp = f"{day.year:04d}-{day.month:02d}-{day.day:02d}" if day else "undated"
    return f"{stamp}_{photo.id.hex[-8:]}.jpg"


def _digest(path: Path) -> BuiltFile:
    sha256, sha1 = hashlib.sha256(), hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            sha256.update(chunk)
            sha1.update(chunk)
    return BuiltFile(path, sha256.hexdigest(), sha1.hexdigest(), path.stat().st_size)


@dataclass(frozen=True)
class ExportPlan:
    """What a build needs, read from the database, so that no session is held while building."""

    stored: Path
    media_type: str
    page_index: int
    rotation: int
    crop: list[list[float]] | None
    date: dt.datetime | None
    description: str
    names: list[str]
    place: tuple[float, float] | None
    city: str | None


def plan_export(
    db: Session,
    settings: Settings,
    photo: Photo,
    *,
    language: str,
    template: str,
    extra_tags: Iterable[str] = (),
) -> ExportPlan:
    front = side_of(photo, "front")
    source = db.get(SourceFile, front.source_file_id) if front else None
    if front is None or source is None or not source.stored_relpath or not source.media_type:
        raise ExportError("source_missing")
    place = (
        (photo.latitude, photo.longitude)
        if photo.latitude is not None and photo.longitude is not None
        else None
    )
    return ExportPlan(
        stored=settings.data_dir / source.stored_relpath,
        media_type=source.media_type,
        page_index=front.page_index,
        rotation=front.rotation,
        crop=front.crop,
        date=photo.date_value,
        description=render_description(photo, template, language),
        names=list(dict.fromkeys([*(t.name for t in photo.tags), *extra_tags])),
        place=place,
        city=photo.place_name,
    )


def build_planned(
    settings: Settings, plan: ExportPlan, exiftool: ExifTool | None = None
) -> BuiltFile:
    """The final JPEG of the planned front in `data/tmp`; the caller deletes it.

    The original stays as it is, and a back or an envelope is never read. Without `exiftool`,
    every build starts ExifTool twice.
    """
    if not plan.stored.is_file():
        raise ExportError("source_missing", str(plan.stored))
    folder = settings.data_dir / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"export-{uuid.uuid7()}.jpg"
    try:
        try:
            copied = render_final(
                plan.stored,
                path,
                plan.media_type,
                plan.page_index,
                plan.rotation,
                plan.crop,
                max_pixels=settings.max_megapixels * 1_000_000,
                timeout=settings.decode_timeout_seconds,
            )
        except DecodeTimeout as error:
            raise ExportError("render_timeout", str(error)) from error
        except (RuntimeError, UnreadableFile, Image.DecompressionBombError, OSError) as error:
            raise ExportError("render_failed", str(error)) from error
        write_metadata(
            exiftool or settings.exiftool,
            path,
            keep_orientation=copied,
            date=plan.date,
            description=plan.description,
            names=plan.names,
            place=plan.place,
            city=plan.city,
        )
        return _digest(path)
    except BaseException:
        path.unlink(missing_ok=True)
        path.with_name(f"{path.name}_exiftool_tmp").unlink(missing_ok=True)
        raise


def build_export_file(
    db: Session,
    settings: Settings,
    photo: Photo,
    *,
    language: str,
    template: str,
    extra_tags: Iterable[str] = (),
    exiftool: ExifTool | None = None,
) -> BuiltFile:
    plan = plan_export(
        db, settings, photo, language=language, template=template, extra_tags=extra_tags
    )
    return build_planned(settings, plan, exiftool)
