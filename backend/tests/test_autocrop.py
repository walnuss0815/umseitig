import math
import os
from pathlib import Path
from typing import Any
from uuid import uuid7

import cv2
import numpy as np
import pytest
from PIL import Image
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.photos.generate import HEIGHT, SCANNER_BACKGROUND, WIDTH, _back, _front, _paper
from tests.test_import_models import make_side, make_source
from tests.test_queue import load, run_until
from umseitig.config import Settings
from umseitig.jobs.queue import Priority
from umseitig.library.sides import validate_quad
from umseitig.models import Job, PhotoSide, now
from umseitig.storage import autocrop
from umseitig.storage.autocrop import detect
from umseitig.storage.originals import store_original

MARGIN = 80
SAMPLE_DIR = os.environ.get("UMSEITIG_TEST_SAMPLE_DIR")  # read now: the fixtures clear the env
MAX = 300 * 1024 * 1024
Array = Any


def scene(
    photo: Array,
    angle: float,
    *,
    background: tuple[int, int, int] = SCANNER_BACKGROUND,
    notch: bool = False,
    shadow: bool = False,
) -> tuple[Image.Image, list[list[float]]]:
    """The photo on a scanner background, turned by `angle`, and its true normalised corners."""
    canvas = np.full((HEIGHT + 2 * MARGIN, WIDTH + 2 * MARGIN, 3), background, np.uint8)
    if shadow:
        edge = MARGIN + WIDTH
        canvas[MARGIN : MARGIN + HEIGHT + 3, edge : edge + 3] = 170
        canvas[MARGIN + HEIGHT : MARGIN + HEIGHT + 3, MARGIN : edge + 3] = 170
    canvas[MARGIN : MARGIN + HEIGHT, MARGIN : MARGIN + WIDTH] = photo
    if notch:
        cut = np.array([[WIDTH // 2 - 25, 0], [WIDTH // 2 + 25, 0], [WIDTH // 2, 35]])
        cv2.fillPoly(canvas, [cut + MARGIN], background)
    height, width = canvas.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    turned = cv2.warpAffine(
        canvas, matrix, (width, height), flags=cv2.INTER_LINEAR, borderValue=background
    )
    corners = np.array(
        [[MARGIN, MARGIN], [MARGIN + WIDTH, MARGIN], [MARGIN + WIDTH, MARGIN + HEIGHT]]
        + [[MARGIN, MARGIN + HEIGHT]],
        np.float64,
    )
    moved = cv2.transform(corners[None], matrix)[0]
    truth = [[float(x / width), float(y / height)] for x, y in moved]
    return Image.fromarray(turned), truth


def skew_of(corners: list[list[float]], size: tuple[int, int]) -> float:
    (x0, y0), (x1, y1) = corners[0], corners[1]
    return math.degrees(math.atan2((y1 - y0) * size[1], (x1 - x0) * size[0]))


def photo(index: int = 1, seed: int = 1) -> Array:
    return _front(np.random.default_rng(seed), index)


@pytest.mark.parametrize("angle", [0.0, 2.5, -5.0, 8.0])
@pytest.mark.parametrize(("notch", "shadow"), [(False, False), (True, False), (False, True)])
def test_finds_the_photo_on_the_scanner_background(angle: float, notch: bool, shadow: bool) -> None:
    image, truth = scene(photo(), angle, notch=notch, shadow=shadow)
    result = detect(image)
    assert result.origin == "auto"
    assert result.corners is not None
    validate_quad(result.corners)
    for found, expected in zip(result.corners, truth, strict=True):
        assert abs(found[0] - expected[0]) <= 0.01
        assert abs(found[1] - expected[1]) <= 0.01
    assert abs(skew_of(result.corners, image.size) - skew_of(truth, image.size)) <= 0.3


def test_a_white_print_border_is_found_too() -> None:
    image, truth = scene(photo(3), 4.0)
    result = detect(image)
    assert result.origin == "auto"
    assert result.corners is not None
    for found, expected in zip(result.corners, truth, strict=True):
        assert abs(found[0] - expected[0]) <= 0.01
        assert abs(found[1] - expected[1]) <= 0.01


def test_a_clean_full_frame_scan_gets_no_crop() -> None:
    result = detect(Image.fromarray(photo()))
    assert (result.origin, result.corners) == ("none", None)


def test_a_margin_under_half_a_percent_gets_no_crop() -> None:
    canvas = np.full((HEIGHT, WIDTH, 3), SCANNER_BACKGROUND, np.uint8)
    canvas[1:-1, 1:-1] = photo()[1:-1, 1:-1]
    assert detect(Image.fromarray(canvas)).corners is None


def test_a_white_back_on_light_grey_is_unsure() -> None:
    paper = _paper(np.random.default_rng(2))
    image, _ = scene(paper, 3.0)
    result = detect(image)
    assert result.origin == "unsure"
    assert result.corners is not None


def test_text_on_a_full_frame_back_is_no_photo() -> None:
    back = _back(np.random.default_rng(3))
    assert detect(Image.fromarray(back)).corners is None


def test_a_photo_is_found_in_a_grayscale_scan() -> None:
    image, truth = scene(photo(2), -3.0)
    result = detect(image.convert("L").convert("RGB"))
    assert result.origin == "auto"
    assert result.corners is not None
    assert abs(skew_of(result.corners, image.size) - skew_of(truth, image.size)) <= 0.3


def test_the_carrier_sleeve_is_cropped_away(test_photos: dict[str, list[Path]]) -> None:
    with Image.open(test_photos["carrier"][0]) as image:
        result = detect(image.convert("RGB"))
    assert result.origin == "auto"
    assert result.corners is not None


@pytest.fixture
def worker_settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setattr(autocrop, "get_settings", lambda: settings)
    return settings


def add_side(
    db: Session, settings: Settings, image: Image.Image, **fields: Any
) -> tuple[PhotoSide, Job]:
    path = settings.data_dir / f"{uuid7()}.png"
    image.save(path)
    stored = store_original(settings.data_dir, path, max_bytes=MAX)
    source = make_source(db)
    source.stored_relpath, source.media_type = stored.relpath, stored.media_type
    side = make_side(source, **fields)
    db.add(side)
    db.flush()
    autocrop.enqueue_detect(db, side, source)
    db.commit()
    job = db.scalars(select(Job).where(Job.type == "crop.detect")).one()
    return side, job


def rows(db: Session, kind: str) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type == kind).order_by(Job.created_at)))


def test_detect_job_stores_the_crop_and_renders_again(
    worker_settings: Settings, db: Session
) -> None:
    side, job = add_side(db, worker_settings, scene(photo(), 4.0)[0])
    db.add(
        Job(
            type="previews.render",
            payload={"side_id": str(side.id)},
            dedupe_key=f"preview:{side.id}:0",
            state="queued",
        )
    )
    db.commit()
    assert job.priority == Priority.IMPORT
    assert job.dedupe_key == f"crop:{side.id}"
    autocrop.detect_job(job.payload)
    db.expire_all()
    assert side.crop_origin == "auto"
    assert side.crop is not None
    assert side.edit_version == 1
    (render,) = [j for j in rows(db, "previews.render") if j.payload.get("crop")]
    assert render.dedupe_key == f"preview:{side.id}:1"
    assert render.payload["crop"] == side.crop
    assert render.payload["edit_version"] == 1
    assert [j.dedupe_key for j in rows(db, "previews.render")] == [f"preview:{side.id}:1"]


def test_detect_job_on_a_clean_scan_marks_it_checked_and_changes_nothing(
    worker_settings: Settings, db: Session
) -> None:
    side, job = add_side(db, worker_settings, Image.fromarray(photo()))
    autocrop.detect_job(job.payload)
    db.expire_all()
    assert (side.crop, side.crop_origin, side.edit_version) == (None, "auto", 0)
    assert rows(db, "previews.render") == []


def test_detect_job_stores_unsure(worker_settings: Settings, db: Session) -> None:
    image, _ = scene(_paper(np.random.default_rng(2)), 3.0)
    side, job = add_side(db, worker_settings, image)
    autocrop.detect_job(job.payload)
    db.expire_all()
    assert side.crop_origin == "unsure"
    assert side.crop is not None


def test_detect_twice_renders_once(worker_settings: Settings, db: Session) -> None:
    side, job = add_side(db, worker_settings, scene(photo(), 4.0)[0])
    autocrop.detect_job(job.payload)
    autocrop.detect_job(job.payload)
    db.expire_all()
    assert side.edit_version == 1
    assert len(rows(db, "previews.render")) == 1


def test_a_manual_crop_is_never_overwritten(worker_settings: Settings, db: Session) -> None:
    manual = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    side, job = add_side(
        db,
        worker_settings,
        scene(photo(), 4.0)[0],
        crop=manual,
        crop_origin="manual",
        edit_version=5,
    )
    autocrop.detect_job(job.payload)
    db.expire_all()
    assert (side.crop, side.crop_origin, side.edit_version) == (manual, "manual", 5)
    assert rows(db, "previews.render") == []


def test_detect_job_skips_a_purged_side(worker_settings: Settings, db: Session) -> None:
    side, job = add_side(db, worker_settings, scene(photo(), 4.0)[0])
    db.delete(side)
    db.commit()
    autocrop.detect_job(job.payload)
    assert rows(db, "previews.render") == []


def test_detect_job_via_worker(worker_settings: Settings, db: Session) -> None:
    side, job = add_side(db, worker_settings, scene(photo(), 4.0)[0])
    job_id = job.id
    run_until(worker_settings, lambda: load(db, job_id).state == "done")
    db.refresh(side)
    assert side.crop_origin == "auto"


def test_backfill_queues_each_unchecked_side_once(
    worker_settings: Settings, db: Session, engine: Engine
) -> None:
    source = make_source(db)
    source.stored_relpath, source.media_type = "x/y.png", "image/png"
    sides = {
        name: make_side(source, index, crop_origin=origin)
        for index, (name, origin) in enumerate(
            [("new", "none"), ("auto", "auto"), ("unsure", "unsure"), ("manual", "manual")]
        )
    }
    gone = make_side(source, 9, crop_origin="none", discarded_at=now())
    db.add_all([*sides.values(), gone])
    db.commit()
    for _ in range(2):
        autocrop.backfill_job({})
    queued = rows(db, "crop.detect")
    assert [j.dedupe_key for j in queued] == [f"crop:{sides['new'].id}"]
    assert queued[0].priority == Priority.MAINTENANCE
    assert queued[0].payload == {
        "relpath": "x/y.png",
        "side_id": str(sides["new"].id),
        "media_type": "image/png",
        "page_index": 0,
    }


def test_backfill_is_scheduled_once_at_worker_start(db: Session) -> None:
    for _ in range(2):
        autocrop.schedule_backfill(db)
        db.commit()
    (job,) = rows(db, "crop.backfill")
    assert job.dedupe_key == "crop.backfill"


def test_a_started_worker_runs_the_backfill(worker_settings: Settings, db: Session) -> None:
    source = make_source(db)
    source.stored_relpath, source.media_type = "x/y.png", "image/png"
    side = make_side(source)
    db.add(side)
    db.commit()
    run_until(worker_settings, lambda: len(rows(db, "crop.detect")) == 1)
    assert rows(db, "crop.detect")[0].dedupe_key == f"crop:{side.id}"


@pytest.mark.skipif(not SAMPLE_DIR, reason="UMSEITIG_TEST_SAMPLE_DIR is not set")
def test_owner_sample_metrics(capsys: pytest.CaptureFixture[str]) -> None:
    folder = Path(SAMPLE_DIR or "")
    with capsys.disabled():
        for index, path in enumerate(sorted(folder.glob("*.jpg"))):
            with Image.open(path) as image:
                result = detect(image.convert("RGB"))
            print(
                f"sample {index}: {result.origin} skew={result.skew:.2f}"
                f" coverage={result.coverage:.3f}"
                f" fill={result.fill:.3f} contrast={result.contrast:.1f}"
                f" bg_share={result.background_share:.2f}"
                f" corners={'yes' if result.corners else 'no'}"
            )
