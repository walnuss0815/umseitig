"""Suggests the rotation of a front or back with a small image-orientation classifier.

The model is tinylens/image-orientation-small (Apache-2.0, int8 ONNX). Its input is the image
as RGB in 0..1, letterboxed to 224 x 224 with gray (128) padding, normalisation is inside the
model. Its output is the probability for each class `0, 90, 180, 270`: the image is turned
clockwise by that many degrees, so the rotation that makes it upright is the rest to 360.

Detection runs on the side as the previews see it (EXIF, crop) but without the user's rotation, so
the answer is the absolute rotation to store, whatever the side shows now. It only ever becomes a
suggestion: a person confirms it.
"""

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Protocol
from uuid import UUID

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai.origin import is_confirmed, origin_field
from umseitig.ai.schedule import SIDE_KINDS
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.registry import register
from umseitig.models import Photo, PhotoSide, Reading, SourceFile, Suggestion
from umseitig.storage.child import run_in_child
from umseitig.storage.formats import open_side_image, to_srgb
from umseitig.storage.previews import apply_edits

log = logging.getLogger(__name__)

MODEL_NAME = "tinylens/image-orientation-small"
MODEL_REVISION = "dfe36fa8bc66cd6242cde1fc85baba2053c60763"
MODEL_SHA256 = "df53b42101d5b9eaf9acbfb88b82aed9ea491118c2f81b981571f971ceb0ee3c"
MODEL_URL = (
    f"https://huggingface.co/{MODEL_NAME}/resolve/{MODEL_REVISION}/onnx/model_quantized.onnx"
)
PREPROCESSING = "letterbox-224"
SIZE = 224
PAD = (128, 128, 128)
CLASSES = (0, 90, 180, 270)
# The card reports 92.3 % accuracy on photos and 98.3 % on documents (int8). Below this the
# model is guessing between turns (symmetric or top-down scenes); see the measurement report.
MIN_CONFIDENCE = 0.8
# the classifier is a background job: it must not take every core of a small server
THREADS = 2


class Detection(NamedTuple):
    rotation: int  # clockwise degrees to store so that the image is upright
    confidence: float


class Runner(Protocol):
    def run(self, names: None, feed: dict[str, np.ndarray]) -> list[Any]: ...


def preprocess(image: Image.Image) -> np.ndarray:
    """The model input, shape (1, 3, 224, 224), float32."""
    image = image.convert("RGB")
    scale = SIZE / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    resized = image.resize(size, Image.Resampling.BICUBIC)
    canvas = Image.new("RGB", (SIZE, SIZE), PAD)
    canvas.paste(resized, ((SIZE - size[0]) // 2, (SIZE - size[1]) // 2))
    return np.asarray(canvas, np.float32).transpose(2, 0, 1)[None] / 255


def detection_from_probs(probs: Any) -> Detection:
    index = int(np.argmax(probs))
    return Detection((360 - CLASSES[index]) % 360, float(probs[index]))


def detect(session: Runner, image: Image.Image) -> Detection:
    probs = session.run(None, {"pixel_values": preprocess(image)})[0][0]
    return detection_from_probs(probs)


def _detect(
    model: Path,
    path: Path,
    media_type: str,
    page_index: int,
    max_pixels: int,
    crop: list[list[float]] | None,
) -> dict[str, Any]:
    """Decodes the side with its crop, rotation 0, and classifies it. Runs in the child process."""
    import onnxruntime  # only the child pays for the import

    onnxruntime.set_default_logger_severity(3)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = THREADS
    session = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    upright = to_srgb(open_side_image(path, media_type, page_index, max_pixels=max_pixels))
    found = detect(session, apply_edits(upright, 0, crop))
    return {"rotation": found.rotation, "confidence": found.confidence}


def suggest_rotation(db: Session, side: PhotoSide, found: Detection, reading: Reading) -> None:
    """Keeps at most one open rotation suggestion per side, and only a confident, new one.

    A confirmed rotation (`manual`, `accepted`, `merged`) is never touched, an ignored value does
    not come back, and an open suggestion the analysis no longer asks for is `replaced`.
    """
    field = origin_field("rotation", side.kind)
    if side.photo_id is None or field is None or is_confirmed(db, side.photo_id, field):
        return
    key = str(found.rotation)
    ours = (Suggestion.side_id == side.id, Suggestion.field == "rotation")
    ignored = db.scalar(
        select(Suggestion.id).where(
            *ours, Suggestion.state == "ignored", Suggestion.value_key == key
        )
    )
    wanted = (
        found.confidence >= MIN_CONFIDENCE and found.rotation != side.rotation and ignored is None
    )
    kept = False
    for old in db.scalars(select(Suggestion).where(*ours, Suggestion.state == "open")):
        if wanted and old.value_key == key:
            kept = True
        else:
            old.state = "replaced"
    if wanted and not kept:
        db.add(
            Suggestion(
                photo_id=side.photo_id,
                side_id=side.id,
                field="rotation",
                value={"rotation": found.rotation},
                value_key=key,
                origin="model",
                reading_ids=[str(reading.id)],
            )
        )


@register("orientation.detect")
def orientation_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    if not settings.orientation_model.is_file():
        log.warning("no orientation model at %s: no rotation suggested", settings.orientation_model)
        return
    side_id = UUID(payload["side_id"])
    version = payload["edit_version"]
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            found = db.execute(
                select(
                    PhotoSide.kind,
                    PhotoSide.photo_id,
                    PhotoSide.edit_version,
                    PhotoSide.crop,
                    PhotoSide.page_index,
                    SourceFile.stored_relpath,
                    SourceFile.media_type,
                )
                .join(SourceFile, SourceFile.id == PhotoSide.source_file_id)
                .join(Photo, Photo.id == PhotoSide.photo_id)
                .where(PhotoSide.id == side_id, Photo.deleted_at.is_(None))
            ).one_or_none()
            if (
                found is None  # purged or trashed while the job waited
                or found.kind not in SIDE_KINDS
                or found.edit_version != version  # its own render queued the newer version
                or found.stored_relpath is None
                or is_confirmed(db, found.photo_id, origin_field("rotation", found.kind) or "")
            ):
                return
        started = time.monotonic()
        result = run_in_child(
            _detect,
            settings.orientation_model,
            settings.data_dir / found.stored_relpath,
            found.media_type or "image/jpeg",
            found.page_index,
            settings.max_megapixels * 1_000_000,
            found.crop,
            timeout=settings.decode_timeout_seconds,
        )
        with Session(engine) as db, db.begin():
            side = db.get(PhotoSide, side_id)
            if side is None or side.edit_version != version or side.kind != found.kind:
                return  # changed meanwhile: the new version has its own job
            reading = Reading(
                side_id=side_id,
                task="orientation",
                model=MODEL_NAME,
                model_version=MODEL_REVISION,
                prompt_version=PREPROCESSING,
                edit_version=version,
                result=result,
                duration_ms=round((time.monotonic() - started) * 1000),
            )
            db.add(reading)
            db.flush()
            suggest_rotation(db, side, Detection(**result), reading)
    finally:
        engine.dispose()


# The reading jobs of a side (set by the module that queues them): after an accepted rotation they
# must run again on the turned image. The rotation bumps the edit version, so their own dedupe
# keys do not hold them back.
requeue_readings: Callable[[Session, PhotoSide], None] | None = None


def on_rotation_changed(db: Session, side: PhotoSide) -> None:
    if requeue_readings is not None:
        requeue_readings(db, side)
