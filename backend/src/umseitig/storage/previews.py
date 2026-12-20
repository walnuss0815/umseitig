import math
import os
import re
import uuid
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from umseitig.ai.schedule import enqueue_orientation, enqueue_readings
from umseitig.analysis.schedule import enqueue_analysis
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import Job, PhotoSide, SourceFile
from umseitig.storage.child import run_in_child
from umseitig.storage.cleanup import delete_unreferenced_files
from umseitig.storage.formats import open_side_image, to_srgb

SIZES = (400, 2048)


def preview_relpaths(side_id: UUID, edit_version: int) -> dict[str, str]:
    base = f"previews/{side_id.hex[:2]}/{side_id.hex[2:4]}/{side_id}-{edit_version}"
    return {
        "400": f"{base}-400.webp",
        "2048": f"{base}-2048.webp",
        "full": f"{base}-full.jpg",
    }


def raw_relpath(side_id: UUID) -> str:
    return f"previews/{side_id.hex[:2]}/{side_id.hex[2:4]}/{side_id}-raw-2048.webp"


def existing_versions(data_dir: Path, side_id: UUID) -> dict[int, list[Path]]:
    """The preview files on disk by edit version; the unedited raw copy is not one of them."""
    folder = data_dir / "previews" / side_id.hex[:2] / side_id.hex[2:4]
    pattern = re.compile(rf"{side_id}-(\d+)-(?:400\.webp|2048\.webp|full\.jpg)")
    found: dict[int, list[Path]] = {}
    for path in folder.glob(f"{side_id}-*"):
        if match := pattern.fullmatch(path.name):
            found.setdefault(int(match[1]), []).append(path)
    return found


def open_file(path: Path) -> tuple[BinaryIO, str, int] | None:
    """The open file, its ETag and size, or None if it is gone: renders delete older versions.

    The caller closes the file; once open it stays readable even if a render deletes it.
    """
    try:
        file = path.open("rb")
    except FileNotFoundError:
        return None
    stat = os.fstat(file.fileno())
    return file, f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"', stat.st_size


def read_file(path: Path) -> tuple[bytes, str] | None:
    """The file's bytes and ETag, or None if it is gone."""
    if (opened := open_file(path)) is None:
        return None
    file, etag, _ = opened
    with file:
        return file.read(), etag


def candidates(data_dir: Path, side_id: UUID, kind: str, wanted: int) -> Iterator[Path]:
    """Files to serve for `kind` (400, 2048 or full): the wanted version, then the newest ones."""
    yield data_dir / preview_relpaths(side_id, wanted)[kind]
    # the render of this version may still be queued: then the newest one that exists
    suffix = {"400": "400.webp", "2048": "2048.webp", "full": "full.jpg"}[kind]
    versions = existing_versions(data_dir, side_id)
    for number in sorted(versions, reverse=True):
        yield from (p for p in versions[number] if p.name.endswith(suffix))


def _save(image: Image.Image, path: Path, **options: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("wb") as file:
            image.save(file, **options)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def apply_edits(image: Image.Image, rotation: int, crop: list[list[float]] | None) -> Image.Image:
    """Crops to the quad (corners top-left, top-right, bottom-right, bottom-left), then rotates
    clockwise by `rotation` degrees."""
    if crop:
        top_left, top_right, bottom_right, bottom_left = (
            (x * image.width, y * image.height) for x, y in crop
        )
        wide = max(math.dist(top_left, top_right), math.dist(bottom_left, bottom_right))
        high = max(math.dist(top_left, bottom_left), math.dist(top_right, bottom_right))
        size = (max(1, round(wide)), max(1, round(high)))
        # Pillow wants the source corners as top-left, bottom-left, bottom-right, top-right
        quad = (*top_left, *bottom_left, *bottom_right, *top_right)
        image = image.transform(size, Image.Transform.QUAD, quad, Image.Resampling.BICUBIC)
    turn = {
        90: Image.Transpose.ROTATE_270,
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_90,
    }
    return image.transpose(turn[rotation]) if rotation else image


def _render(
    data_dir: Path,
    relpath: str,
    side_id: UUID,
    edit_version: int,
    max_pixels: int,
    media_type: str,
    page_index: int,
    rotation: int,
    crop: list[list[float]] | None,
) -> None:
    paths = preview_relpaths(side_id, edit_version)
    upright = to_srgb(
        open_side_image(data_dir / relpath, media_type, page_index, max_pixels=max_pixels)
    )
    if not (data_dir / raw_relpath(side_id)).exists():  # sides from before raw copies lack one
        raw = upright.copy()
        raw.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        _save(raw, data_dir / raw_relpath(side_id), format="WEBP", quality=80)
    image = apply_edits(upright, rotation, crop)
    for size in SIZES:
        small = image.copy()
        small.thumbnail((size, size), Image.Resampling.LANCZOS)
        _save(small, data_dir / paths[str(size)], format="WEBP", quality=80)
    _save(image, data_dir / paths["full"], format="JPEG", quality=90)
    versions = existing_versions(data_dir, side_id)
    # a render that came late goes only once a newer version is complete
    newest = max(
        (v for v, files in versions.items() if len(files) == len(SIZES) + 1), default=edit_version
    )
    for version, files in versions.items():
        if version != newest:
            for path in files:
                path.unlink(missing_ok=True)


def render_previews(
    data_dir: Path,
    relpath: str,
    side_id: UUID,
    edit_version: int,
    *,
    max_pixels: int,
    media_type: str = "image/jpeg",
    page_index: int = 0,
    rotation: int = 0,
    crop: list[list[float]] | None = None,
    timeout: float = 300,
) -> None:
    run_in_child(
        _render,
        data_dir,
        relpath,
        side_id,
        edit_version,
        max_pixels,
        media_type,
        page_index,
        rotation,
        crop,
        timeout=timeout,
    )


def render_dedupe_key(side: PhotoSide) -> str:
    return f"preview:{side.id}:{side.edit_version}"


def enqueue_render(db: Session, side: PhotoSide) -> bool:
    """Queues the render of the side's current edit version, once per version.

    False when there is nothing to render from: the source file was never stored.
    """
    file = db.get_one(SourceFile, side.source_file_id)
    if file.stored_relpath is None:
        return False
    enqueue(
        db,
        "previews.render",
        {
            "relpath": file.stored_relpath,
            "side_id": str(side.id),
            "edit_version": side.edit_version,
            "media_type": file.media_type,
            "page_index": side.page_index,
            "rotation": side.rotation,
            "crop": side.crop,
        },
        priority=Priority.PREVIEW,
        dedupe_key=render_dedupe_key(side),
    )
    return True


def drop_queued_renders(db: Session, side_ids: Collection[UUID]) -> None:
    db.execute(
        delete(Job).where(
            Job.type == "previews.render",
            Job.state == "queued",
            Job.payload["side_id"].as_string().in_([str(s) for s in side_ids]),
        )
    )


def rerender(
    db: Session, side: PhotoSide, *, crop_changed: bool = False, turned: bool = False
) -> None:
    """After a rotation or crop change: a new edit version and its render.

    `turned` is for a rotation alone: the analysis sees the front upright, so it stays valid.
    """
    if crop_changed:
        side.crop_origin = "manual"
    if turned and side.analysed_version == side.edit_version:
        side.analysed_version += 1
    side.edit_version += 1
    enqueue_render(db, side)


@register("previews.render")
def render_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    side_id = UUID(payload["side_id"])
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            if db.get(PhotoSide, side_id) is None:  # purged while the job waited
                return
        try:
            render_previews(
                settings.data_dir,
                payload["relpath"],
                side_id,
                payload["edit_version"],
                max_pixels=settings.max_megapixels * 1_000_000,
                media_type=payload.get("media_type", "image/jpeg"),
                page_index=payload.get("page_index", 0),
                rotation=payload.get("rotation", 0),
                crop=payload.get("crop"),
                timeout=settings.decode_timeout_seconds,
            )
        except Exception:
            with Session(engine) as db:
                gone = db.get(PhotoSide, side_id) is None
            # the side was purged during the render and took the original or the folder with it
            if not gone:
                raise
        with Session(engine) as db:  # a purge during the render must not leave its output behind
            delete_unreferenced_files(db, settings.data_dir, set(), {side_id})
        with Session(engine) as db, db.begin():
            # a side that is not a front yet is queued by the search, once its photo is visible
            kind, analysed = db.execute(
                select(PhotoSide.kind, PhotoSide.analysed_version).where(PhotoSide.id == side_id)
            ).one_or_none() or (None, None)
            if kind == "front" and analysed != payload["edit_version"]:
                enqueue_analysis(db, side_id, payload["edit_version"])
            # likewise for the rotation check of a side that is not shown yet
            if (side := db.get(PhotoSide, side_id)) is not None:
                enqueue_orientation(db, side, settings.orientation_model)
            enqueue_readings(db, [side_id])
    finally:
        engine.dispose()
