"""The jobs `ai.read_back`, `ai.read_front` and `ai.read_envelope`: one reading per side, reader,
model and edit version.

What a model returns is text from a photograph: data. It is stored as it came and may only be
shown escaped, never as markup or as an instruction to anything.
"""

import io
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai import client, prompts, readers
from umseitig.ai.readers_config import api_key
from umseitig.ai.schedule import done, language_name, readable
from umseitig.ai.settings import image_long_edge
from umseitig.ai.suggest import queue_suggestions
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.queue import READER_KEY, RetryLater
from umseitig.jobs.registry import register
from umseitig.models import AiReader, Photo, PhotoSide, Reading, SourceFile
from umseitig.places.custom import known_places
from umseitig.storage.child import run_in_child
from umseitig.storage.formats import open_side_image, to_srgb
from umseitig.storage.previews import apply_edits

log = logging.getLogger(__name__)

JPEG_QUALITY = 90


def crop_size(size: tuple[int, int], crop: list[list[float]] | None) -> tuple[float, float]:
    """The size in pixels of what `apply_edits` cuts out of a picture of this size."""
    if not crop:
        return size
    top_left, top_right, bottom_right, bottom_left = ((x * size[0], y * size[1]) for x, y in crop)
    return (
        max(math.dist(top_left, top_right), math.dist(bottom_left, bottom_right)),
        max(math.dist(top_left, bottom_left), math.dist(top_right, bottom_right)),
    )


def render_input(
    path: Path,
    media_type: str,
    page_index: int,
    max_pixels: int,
    rotation: int,
    crop: list[list[float]] | None,
    long_edge: int,
) -> bytes:
    """The side as the model sees it: upright by EXIF, cropped, rotated, at most `long_edge`
    pixels on its long side, as JPEG. Runs in the child process."""
    upright = to_srgb(open_side_image(path, media_type, page_index, max_pixels=max_pixels))
    # a crop warps the whole picture, which is slow and large for a big scan; shrink by what the
    # crop itself can spare: twice the long edge of its own size is left
    wide, high = crop_size(upright.size, crop)
    if (factor := int(max(wide, high) // (2 * long_edge))) > 1:
        upright = upright.reduce(factor)
    image = apply_edits(upright, rotation, crop)
    image.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


@dataclass(frozen=True)
class Plan:
    reader: AiReader
    key: str | None
    language: str
    path: Path
    media_type: str
    page_index: int
    rotation: int
    crop: list[list[float]] | None
    edit_version: int
    long_edge: int
    max_pixels: int
    places: list[str]


def _plan(db: Session, task: prompts.Task, payload: dict[str, Any]) -> Plan | None:
    """What to read, or None when the job no longer applies: the reader is gone or off, the side
    is gone, hidden or edited since (a newer job reads that), or it has a reading already."""
    settings = get_settings()
    reader = db.scalar(select(AiReader).where(AiReader.slot == payload[READER_KEY]))
    if reader is None or not reader.enabled:
        return None
    row = db.execute(
        select(PhotoSide, SourceFile)
        .join(SourceFile, SourceFile.id == PhotoSide.source_file_id)
        .outerjoin(Photo, Photo.id == PhotoSide.photo_id)
        .where(PhotoSide.id == UUID(payload["side_id"]), PhotoSide.kind == task.name, readable())
    ).one_or_none()
    if row is None or row.PhotoSide.edit_version != payload["edit_version"]:
        return None
    side, file = row.PhotoSide, row.SourceFile
    language = language_name(db)
    if not payload.get("again") and db.scalar(
        select(Reading.id)
        .where(
            Reading.side_id == side.id,
            Reading.task == task.name,
            Reading.reader_slot == reader.slot,
            Reading.model == reader.model,
            done(),
            Reading.edit_version == side.edit_version,
            Reading.prompt_version == task.version(language),
        )
        .limit(1)
    ):
        return None
    if file.stored_relpath is None:
        return None
    return Plan(
        reader=reader,
        key=api_key(settings, reader),
        language=language,
        path=settings.data_dir / file.stored_relpath,
        media_type=file.media_type or "image/jpeg",
        page_index=side.page_index,
        rotation=side.rotation,
        crop=side.crop,
        edit_version=side.edit_version,
        long_edge=image_long_edge(db),
        max_pixels=settings.max_megapixels * 1_000_000,
        places=known_places(db),
    )


def _hold_back(engine: Any, slot: str, error: client.Unreachable) -> RetryLater:
    with Session(engine) as db, db.begin():
        delay = readers.mark_unreachable(db, slot, datetime.now(UTC), str(error))
    log.warning("reader %s is unreachable (%s), trying again in %s", slot, error, delay)
    return RetryLater(delay)


def _read(task: prompts.Task, payload: dict[str, Any]) -> None:
    settings = get_settings()
    slot = payload[READER_KEY]
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            plan = _plan(db, task, payload)
        if plan is None:
            return
        reader = plan.reader
        try:
            offered = client.models(reader.url, plan.key)
            image = run_in_child(
                render_input,
                plan.path,
                plan.media_type,
                plan.page_index,
                plan.max_pixels,
                plan.rotation,
                plan.crop,
                plan.long_edge,
                timeout=settings.decode_timeout_seconds,
            )
            prompt = task.prompt(plan.language, plan.places)
            answer = client.ask(reader.url, plan.key, reader.model, task, prompt, image)
        except client.Unreachable as error:
            raise _hold_back(engine, slot, error) from error
        version = client.version_of(next((m for m in offered if m["id"] == reader.model), None))
        with Session(engine) as db, db.begin():
            reading = Reading(
                side_id=UUID(payload["side_id"]),
                task=task.name,
                reader_slot=slot,
                model=reader.model,
                model_version=version,
                prompt_version=task.version(plan.language),
                edit_version=plan.edit_version,
                input_edge=plan.long_edge,
                raw_response=answer.raw,
                result=answer.result,
                error=answer.error,
                duration_ms=answer.duration_ms,
            )
            db.add(reading)
            db.flush()
            queue_suggestions(db, reading)
            readers.mark_reachable(db, slot, datetime.now(UTC))
    finally:
        engine.dispose()


def _job(task: prompts.Task) -> Callable[[dict[str, Any]], None]:
    return lambda payload: _read(task, payload)


for _task in prompts.TASKS.values():
    register(f"ai.read_{_task.name}")(_job(_task))
