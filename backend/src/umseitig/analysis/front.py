from pathlib import Path
from typing import Any
from uuid import UUID

from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from umseitig.analysis.hash import hashes
from umseitig.analysis.quality import rate
from umseitig.analysis.schedule import schedule_search
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.registry import register
from umseitig.models import PhotoSide, SourceFile
from umseitig.storage.child import run_in_child
from umseitig.storage.formats import open_side_image, to_srgb
from umseitig.storage.previews import apply_edits

QUALITY_SIZE = 1024
HASH_SIZE = 256


def fingerprint(image: Image.Image, dpi: int | None = None) -> dict[str, Any]:
    """Hashes and quality of a front that is cropped and unrotated already."""
    short_edge = min(image.size)
    image = image.copy()
    image.thumbnail((QUALITY_SIZE, QUALITY_SIZE), Image.Resampling.LANCZOS)
    quality = rate(image, dpi, short_edge)
    image.thumbnail((HASH_SIZE, HASH_SIZE), Image.Resampling.LANCZOS)
    return {
        "hashes": hashes(image),
        "sharpness": quality.sharpness,
        "exposure": quality.exposure,
        "resolution": quality.resolution,
        "total": quality.total,
    }


def _analyse(
    path: Path,
    media_type: str,
    page_index: int,
    max_pixels: int,
    crop: list[list[float]] | None,
    dpi: int | None,
) -> dict[str, Any]:
    """Decodes the front with its crop applied and rotation 0. Runs in the child process."""
    upright = to_srgb(open_side_image(path, media_type, page_index, max_pixels=max_pixels))
    return fingerprint(apply_edits(upright, 0, crop), dpi)


@register("analysis.front")
def analysis_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    side_id = UUID(payload["side_id"])
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            found = db.execute(
                select(
                    PhotoSide.kind,
                    PhotoSide.edit_version,
                    PhotoSide.crop,
                    PhotoSide.dpi,
                    PhotoSide.page_index,
                    SourceFile.stored_relpath,
                    SourceFile.media_type,
                )
                .join(SourceFile, SourceFile.id == PhotoSide.source_file_id)
                .where(PhotoSide.id == side_id)
            ).one_or_none()
        if found is None or found.kind != "front" or found.stored_relpath is None:
            return  # purged, or not (yet) a front: a later pairing queues it again
        result = run_in_child(
            _analyse,
            settings.data_dir / found.stored_relpath,
            found.media_type or "image/jpeg",
            found.page_index,
            settings.max_megapixels * 1_000_000,
            found.crop,
            found.dpi,
            timeout=settings.decode_timeout_seconds,
        )
        first, second, third, fourth = result["hashes"]
        with Session(engine) as db, db.begin():
            # a crop change meanwhile makes this stale: its own render queues the next analysis
            changed = db.execute(
                update(PhotoSide)
                .where(
                    PhotoSide.id == side_id,
                    PhotoSide.kind == "front",
                    PhotoSide.edit_version == found.edit_version,
                )
                .values(
                    hash_0=first,
                    hash_90=second,
                    hash_180=third,
                    hash_270=fourth,
                    quality_sharpness=result["sharpness"],
                    quality_exposure=result["exposure"],
                    quality_resolution=result["resolution"],
                    quality_total=result["total"],
                    analysed_version=found.edit_version,
                )
                .returning(PhotoSide.id)
            )
            if changed.first() is not None:
                schedule_search(db)
    finally:
        engine.dispose()
