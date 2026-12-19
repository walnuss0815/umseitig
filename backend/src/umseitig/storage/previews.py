import os
import uuid
from pathlib import Path
from typing import Any
from uuid import UUID

from PIL import Image
from sqlalchemy.orm import Session

from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.registry import register
from umseitig.models import PhotoSide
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


def _render(
    data_dir: Path,
    relpath: str,
    side_id: UUID,
    edit_version: int,
    max_pixels: int,
    media_type: str,
    page_index: int,
) -> None:
    paths = preview_relpaths(side_id, edit_version)
    image = to_srgb(
        open_side_image(data_dir / relpath, media_type, page_index, max_pixels=max_pixels)
    )
    for size in SIZES:
        small = image.copy()
        small.thumbnail((size, size), Image.Resampling.LANCZOS)
        _save(small, data_dir / paths[str(size)], format="WEBP", quality=80)
    _save(image, data_dir / paths["full"], format="JPEG", quality=90)


def render_previews(
    data_dir: Path,
    relpath: str,
    side_id: UUID,
    edit_version: int,
    *,
    max_pixels: int,
    media_type: str = "image/jpeg",
    page_index: int = 0,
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
        timeout=timeout,
    )


@register("previews.render")
def render_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    side_id = UUID(payload["side_id"])
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            if db.get(PhotoSide, side_id) is None:  # purged while the job waited
                return
        render_previews(
            settings.data_dir,
            payload["relpath"],
            side_id,
            payload["edit_version"],
            max_pixels=settings.max_megapixels * 1_000_000,
            media_type=payload.get("media_type", "image/jpeg"),
            page_index=payload.get("page_index", 0),
            timeout=settings.decode_timeout_seconds,
        )
        with Session(engine) as db:  # a purge during the render must not leave its output behind
            delete_unreferenced_files(db, settings.data_dir, set(), {side_id})
    finally:
        engine.dispose()
