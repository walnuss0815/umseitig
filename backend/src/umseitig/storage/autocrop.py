import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import cv2
import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.config import get_settings
from umseitig.db import lock_rows, make_engine
from umseitig.jobs.queue import Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import Job, Photo, PhotoSide, SourceFile
from umseitig.storage.child import run_in_child
from umseitig.storage.formats import open_side_image, to_srgb
from umseitig.storage.previews import drop_queued_renders, rerender

WORK_SIZE = 1600  # long edge of the copy the detection runs on
RING = 0.02  # share of the shorter side that is read as background
OPEN = 0.02  # of the shorter side: streaks and dust thinner than this are not the photo
SUPPORT = 0.25  # an edge needs this share of the photo's width or height, else it is a tab
FRAME = 2  # px at the image edge that are never photo: scanner edge lines
TOLERANCE = 12  # max channel difference that still counts as background
MIN_BACKGROUND = 0.25  # share of the ring that must look like one background colour
MIN_REGION = 0.2  # smaller regions are dust or text, not a photo
COVERAGE = (0.5, 0.995)
MIN_FILL = 0.92
CLEAR_CONTRAST = 18
ASPECT = (0.4, 2.5)
INSET = 0.004  # of the shorter side, drops the shadow along the edge
SKIP_SKEW = 0.3  # degrees
SKIP_MARGIN = 0.005
TOUCH = 0.2  # share of a scan edge the region must cover to count as touching it
TIGHT_COVERAGE = 0.85  # a skewed region that spans the scan needs this much to be sure
NEAR_WHITE = (
    245  # a background this bright (every channel) cannot be told from a white print border
)
NEAR_BLACK = 40  # likewise for a dark one

Origin = Literal["auto", "unsure", "none"]


@dataclass(frozen=True)
class CropResult:
    origin: Origin
    corners: list[list[float]] | None
    skew: float = 0.0
    coverage: float = 0.0
    fill: float = 0.0
    contrast: float = 0.0
    background_share: float = 0.0


def _background(rgb: np.ndarray[Any, Any]) -> tuple[np.ndarray[Any, Any], float]:
    """The most common colour along the image border, and the share of the border that has it."""
    height, width = rgb.shape[:2]
    band = max(4, round(RING * min(height, width)))
    ring = np.concatenate(
        [
            rgb[:band].reshape(-1, 3),
            rgb[-band:].reshape(-1, 3),
            rgb[band:-band, :band].reshape(-1, 3),
            rgb[band:-band, -band:].reshape(-1, 3),
        ]
    ).astype(np.int16)
    bins = ring // 8
    key = bins[:, 0] * 1024 + bins[:, 1] * 32 + bins[:, 2]
    values, counts = np.unique(key, return_counts=True)
    seed = ring[key == values[counts.argmax()]].mean(axis=0)
    close = np.abs(ring - seed).max(axis=1) <= TOLERANCE
    return np.median(ring[close], axis=0), float(close.mean())


def _upright(box: np.ndarray[Any, Any]) -> tuple[np.ndarray[Any, Any], float]:
    """The corners clockwise from the one that is top-left once the photo is turned upright, and
    the skew in degrees (positive: the top edge runs downhill)."""
    centre = box.mean(axis=0)
    ordered = box[np.argsort(np.arctan2(box[:, 1] - centre[1], box[:, 0] - centre[0]))]
    angles = [
        math.degrees(math.atan2(*(ordered[(k + 1) % 4] - ordered[k])[::-1])) for k in range(4)
    ]
    start = min(range(4), key=lambda k: abs(angles[k]))
    return np.roll(ordered, -start, axis=0), angles[start]


def _largest(mask: np.ndarray[Any, Any]) -> np.ndarray[Any, Any] | None:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return max(contours, key=cv2.contourArea) if contours else None


def _outline(mask: np.ndarray[Any, Any]) -> np.ndarray[Any, Any] | None:
    """The outline of the largest region. Streaks and dust are opened away; tabs that stick out
    of the photo are cut off where fewer than SUPPORT of the photo's width or height is left."""
    size = max(3, round(OPEN * min(mask.shape)) | 1)
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    )
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    )
    outline = _largest(mask)
    if outline is None:
        return None
    box, _ = _upright(cv2.boxPoints(cv2.minAreaRect(outline)))
    ys, xs = np.nonzero(cv2.fillPoly(np.zeros_like(mask), [outline], 1))
    points = np.column_stack([xs, ys]) - box[0]
    keep = np.ones(len(points), bool)
    for edge in (box[1] - box[0], box[3] - box[0]):
        along = points @ (edge / np.linalg.norm(edge))
        low = np.floor(along.min())
        counts = np.bincount((along - low).astype(int))
        solid = np.flatnonzero(counts >= SUPPORT * counts.max())
        keep &= (along >= low + solid[0] - 2) & (along < low + solid[-1] + 3)
    trimmed = np.zeros_like(mask)
    trimmed[ys[keep], xs[keep]] = 1
    return _largest(trimmed)


def detect(image: Image.Image) -> CropResult:
    """Finds the photo's outline: pixels that differ from the background colour at the image
    border form a region, and the smallest rotated rectangle around it is the crop."""
    scale = min(1.0, WORK_SIZE / max(image.size))
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    rgb = np.asarray(image.resize(size, Image.Resampling.BOX).convert("RGB"))
    height, width = rgb.shape[:2]
    background, share = _background(rgb)
    if share < MIN_BACKGROUND:
        return CropResult("none", None, background_share=share)
    extreme = bool(background.min() >= NEAR_WHITE or background.max() < NEAR_BLACK)
    # without a clear answer, a very bright or dark background is left to the owner
    unclear = CropResult("unsure" if extreme else "none", None, background_share=share)
    distance = np.abs(cv2.GaussianBlur(rgb, (5, 5), 0).astype(np.int16) - background).max(axis=2)
    mask = (distance > TOLERANCE).astype(np.uint8)
    mask[:FRAME], mask[-FRAME:], mask[:, :FRAME], mask[:, -FRAME:] = 0, 0, 0, 0
    outline = _outline(mask)
    if outline is None:
        return unclear
    coverage = cv2.contourArea(outline) / (width * height)
    if coverage < MIN_REGION:
        return unclear
    filled = cv2.fillPoly(np.zeros_like(mask), [outline], 1)
    box, skew = _upright(cv2.boxPoints(cv2.minAreaRect(outline)))
    edges = (np.linalg.norm(box[1] - box[0]), np.linalg.norm(box[3] - box[0]))
    fill = cv2.contourArea(cv2.convexHull(outline)) / (edges[0] * edges[1])
    margins = (
        box[:, 0].min() / width,
        (width - 1 - box[:, 0].max()) / width,
        box[:, 1].min() / height,
        (height - 1 - box[:, 1].max()) / height,
    )
    tight = (margins[0] < SKIP_MARGIN and margins[1] < SKIP_MARGIN) or (
        margins[2] < SKIP_MARGIN and margins[3] < SKIP_MARGIN
    )
    if abs(skew) < SKIP_SKEW and tight:  # as wide or as high as the scan: nothing to cut off
        return CropResult("none", None, skew, coverage, fill, 0.0, share)
    edge_band = (filled - cv2.erode(filled, np.ones((15, 15), np.uint8))).astype(bool)
    contrast = float(np.median(distance[edge_band]))
    if contrast < TOLERANCE:
        return replace(unclear, skew=skew, coverage=coverage, fill=fill, contrast=contrast)
    # a skewed region that reaches both sides is often detail cut off by a flat sky or backdrop
    edge = FRAME + 3
    spans = (
        filled[:, :edge].any(axis=1).mean() > TOUCH and filled[:, -edge:].any(axis=1).mean() > TOUCH
    ) or (filled[:edge].any(axis=0).mean() > TOUCH and filled[-edge:].any(axis=0).mean() > TOUCH)
    unsupported = spans and abs(skew) >= SKIP_SKEW and coverage < TIGHT_COVERAGE
    sure = (
        not extreme
        and not unsupported
        and (
            COVERAGE[0] <= coverage <= COVERAGE[1]
            and fill >= MIN_FILL
            and contrast >= CLEAR_CONTRAST
            and ASPECT[0] <= edges[0] / edges[1] <= ASPECT[1]
        )
    )
    inset = INSET * min(width, height)
    across, down = (box[1] - box[0]) / edges[0] * inset, (box[3] - box[0]) / edges[1] * inset
    inner = box + np.array([across + down, -across + down, -across - down, across - down])
    corners = np.clip((inner + 0.5) / (width, height), 0, 1).round(4).tolist()
    return CropResult("auto" if sure else "unsure", corners, skew, coverage, fill, contrast, share)


def _detect_file(path: Path, media_type: str, page_index: int, max_pixels: int) -> CropResult:
    return detect(to_srgb(open_side_image(path, media_type, page_index, max_pixels=max_pixels)))


def enqueue_detect(
    db: Session, side: PhotoSide, file: SourceFile, *, priority: int = Priority.IMPORT
) -> None:
    enqueue(
        db,
        "crop.detect",
        {
            "relpath": file.stored_relpath,
            "side_id": str(side.id),
            "media_type": file.media_type,
            "page_index": side.page_index,
        },
        priority=priority,
        dedupe_key=f"crop:{side.id}",
    )


def _store(db: Session, side_id: UUID, result: CropResult) -> None:
    photo_id = db.scalar(select(PhotoSide.photo_id).where(PhotoSide.id == side_id))
    if photo_id is not None:
        lock_rows(db, Photo, [photo_id])  # an edit of the same photo waits for this one
    side = db.scalars(
        select(PhotoSide).where(PhotoSide.id == side_id).execution_options(populate_existing=True)
    ).one_or_none()
    if side is None or side.crop_origin == "manual":
        return
    changed = side.crop != result.corners
    # "none" is recorded as "auto" without corners: checked, nothing to cut away. Only sides never
    # checked keep "none", which is what the backfill looks for.
    side.crop, side.crop_origin = (
        result.corners,
        "auto" if result.origin == "none" else result.origin,
    )
    if changed:
        drop_queued_renders(
            db, [side.id]
        )  # the first render has not run yet: skip the uncropped one
        rerender(db, side)


@register("crop.detect")
def detect_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    side_id = UUID(payload["side_id"])
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            side = db.get(PhotoSide, side_id)
            if side is None or side.crop_origin == "manual" or side.discarded_at is not None:
                return
        result = run_in_child(
            _detect_file,
            settings.data_dir / payload["relpath"],
            payload.get("media_type", "image/jpeg"),
            payload.get("page_index", 0),
            settings.max_megapixels * 1_000_000,
            timeout=settings.decode_timeout_seconds,
        )
        with Session(engine) as db, db.begin():
            _store(db, side_id, result)
    finally:
        engine.dispose()


def schedule_backfill(db: Session) -> None:
    enqueue(db, "crop.backfill", {}, priority=Priority.MAINTENANCE, dedupe_key="crop.backfill")


@register("crop.backfill")
def backfill_job(_: dict[str, Any]) -> None:
    """Queues a detection for every side that was never checked. A side whose detection already
    failed for good is marked unsure instead."""
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db, db.begin():
            unchecked = db.execute(
                select(PhotoSide, SourceFile)
                .join(SourceFile, SourceFile.id == PhotoSide.source_file_id)
                .where(
                    PhotoSide.crop_origin == "none",
                    PhotoSide.discarded_at.is_(None),
                    SourceFile.stored_relpath.is_not(None),
                )
            ).all()
            failed = set(
                db.scalars(
                    select(Job.dedupe_key).where(Job.type == "crop.detect", Job.state == "failed")
                )
            )
            for side, file in unchecked:
                if f"crop:{side.id}" in failed:
                    side.crop_origin = "unsure"  # an owner looks at it; no endless retries
                else:
                    enqueue_detect(db, side, file, priority=Priority.MAINTENANCE)
    finally:
        engine.dispose()
