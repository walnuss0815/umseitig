import hashlib
import http.client
import importlib.abc
import importlib.util
import logging
import os
import shutil
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import cv2
import numpy as np
import pytest
from PIL import Image
from sqlalchemy import delete, event, select, update
from sqlalchemy.orm import Session

from tests.test_analysis import add_photo, front_of, save
from tests.test_import_models import make_side, make_source
from umseitig.ai import orientation, orientation_model, schedule
from umseitig.ai.orientation import Detection, detect, detection_from_probs, preprocess
from umseitig.ai.origin import set_origin
from umseitig.analysis import pairs
from umseitig.config import Settings
from umseitig.jobs import registry
from umseitig.jobs.queue import Priority
from umseitig.models import Job, Photo, PhotoSide, Reading, Suggestion
from umseitig.storage import previews

MODELS_CACHE = Path(
    os.environ.get("UMSEITIG_TEST_MODELS_CACHE", Path(tempfile.gettempdir()) / "umseitig-models")
)
# CI sets this: a model that cannot be had is then a failure, not a skip
REQUIRE_MODELS = os.environ.get("UMSEITIG_TEST_REQUIRE_MODELS") == "1"
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.orientation_model = settings.data_dir / "orientation.onnx"
    for module in (orientation, previews, pairs):
        monkeypatch.setattr(module, "get_settings", lambda: settings)


@pytest.fixture
def model(settings: Settings) -> Path:
    """A model file for the job to find; the tests that need a working one use `real_model`."""
    settings.orientation_model.write_bytes(b"not a model")
    return settings.orientation_model


class FakeSession:
    """Stands in for the onnxruntime session: answers with fixed probabilities."""

    def __init__(self, probs: list[float]) -> None:
        self.probs = probs
        self.fed: list[dict[str, np.ndarray]] = []

    def run(self, names: None, feed: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.fed.append(feed)
        return [np.array([self.probs], np.float32)]


# --- preprocessing and classes ---------------------------------------------------------------


def test_preprocess_gives_the_card_input() -> None:
    x = preprocess(Image.new("RGB", (640, 480), (255, 0, 0)))
    assert x.shape == (1, 3, 224, 224)
    assert x.dtype == np.float32
    assert x.min() >= 0 and x.max() <= 1
    assert x[0, :, 112, 112] == pytest.approx([1, 0, 0], abs=0.02)  # channels first, RGB, in 0..1


def test_preprocess_letterboxes_with_gray_and_keeps_the_aspect_ratio() -> None:
    x = preprocess(Image.new("RGB", (448, 224), (255, 255, 255)))  # becomes 224 x 112
    gray = 128 / 255
    assert x[0, :, 10, 100] == pytest.approx([gray] * 3)  # padding above
    assert x[0, :, 214, 100] == pytest.approx([gray] * 3)  # and below
    assert x[0, :, 112, 5] == pytest.approx([1.0] * 3, abs=0.02)
    tall = preprocess(Image.new("RGB", (224, 448), (255, 255, 255)))
    assert tall[0, :, 100, 10] == pytest.approx([gray] * 3)
    assert tall[0, :, 100, 112] == pytest.approx([1.0] * 3, abs=0.02)


def test_preprocess_shrinks_in_two_steps_for_speed(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    original = Image.Image.resize

    def spy(self: Image.Image, size: Any, resample: Any = None, **kwargs: Any) -> Image.Image:
        seen.append(kwargs.get("reducing_gap"))
        return original(self, size, resample, **kwargs)

    monkeypatch.setattr(Image.Image, "resize", spy)
    preprocess(Image.new("RGB", (4000, 3000)))
    assert seen == [3.0]


def test_preprocess_takes_any_mode() -> None:
    assert preprocess(Image.new("L", (30, 20), 200)).shape == (1, 3, 224, 224)
    assert preprocess(Image.new("RGBA", (30, 20), (1, 2, 3, 4))).shape == (1, 3, 224, 224)


@pytest.mark.parametrize(
    ("index", "turn"), [(0, 0), (1, 270), (2, 180), (3, 90)], ids=["0", "90", "180", "270"]
)
def test_the_class_is_how_far_the_image_is_turned_so_the_fix_is_the_rest(
    index: int, turn: int
) -> None:
    probs = [0.02, 0.02, 0.02, 0.02]
    probs[index] = 0.94
    assert detection_from_probs(probs) == Detection(turn, pytest.approx(0.94))  # type: ignore[arg-type]


def test_detect_feeds_pixel_values_and_reports_the_confidence() -> None:
    session = FakeSession([0.1, 0.0, 0.9, 0.0])
    found = detect(session, Image.new("RGB", (40, 30)))
    assert found.rotation == 180 and found.confidence == pytest.approx(0.9)
    (feed,) = session.fed
    assert list(feed) == ["pixel_values"] and feed["pixel_values"].shape == (1, 3, 224, 224)


# --- suggestion rules ------------------------------------------------------------------------


@pytest.fixture
def side(db: Session, settings: Settings, tmp_path: Path) -> PhotoSide:
    photo = add_photo(db, settings, save(Image.new("RGB", (60, 40)), tmp_path, "a.png"), back=True)
    return front_of(db, photo)


def back_of(db: Session, side: PhotoSide) -> PhotoSide:
    return db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == side.photo_id, PhotoSide.kind == "back")
    ).one()


def reading_for(
    db: Session, side: PhotoSide, revision: str = orientation_model.MODEL_REVISION
) -> Reading:
    row = Reading(
        side_id=side.id,
        task="orientation",
        model="m",
        model_version=revision,
        prompt_version="1",
        edit_version=side.edit_version,
    )
    db.add(row)
    db.flush()
    return row


def suggest(db: Session, side: PhotoSide, rotation: int, confidence: float = 0.95) -> None:
    orientation.suggest_rotation(db, side, Detection(rotation, confidence), reading_for(db, side))
    db.commit()


def rotation_suggestions(db: Session, *states: str) -> list[Suggestion]:
    db.expire_all()
    query = select(Suggestion).where(Suggestion.field == "rotation").order_by(Suggestion.created_at)
    if states:
        query = query.where(Suggestion.state.in_(states))
    return list(db.scalars(query))


def test_a_confident_different_rotation_becomes_a_suggestion(db: Session, side: PhotoSide) -> None:
    suggest(db, side, 90)

    (found,) = rotation_suggestions(db)
    assert (found.photo_id, found.side_id, found.album_id) == (side.photo_id, side.id, None)
    assert (found.value, found.value_key, found.origin, found.state) == (
        {"rotation": 90},
        "90",
        "model",
        "open",
    )
    (reading_id,) = found.reading_ids
    assert db.get_one(Reading, UUID(reading_id)).side_id == side.id


def test_the_current_rotation_needs_no_suggestion(db: Session, side: PhotoSide) -> None:
    side.rotation = 180
    suggest(db, side, 180)
    assert rotation_suggestions(db) == []


def test_the_threshold_is_inclusive(db: Session, side: PhotoSide) -> None:
    suggest(db, side, 90, orientation.MIN_CONFIDENCE - 0.001)
    assert rotation_suggestions(db) == []
    suggest(db, side, 90, orientation.MIN_CONFIDENCE)
    assert len(rotation_suggestions(db)) == 1


def test_an_ignored_value_is_not_suggested_again(db: Session, side: PhotoSide) -> None:
    suggest(db, side, 90)
    rotation_suggestions(db)[0].state = "ignored"
    db.commit()

    suggest(db, side, 90)
    assert [s.state for s in rotation_suggestions(db)] == ["ignored"]

    suggest(db, side, 270)  # another value is not ignored
    assert [(s.value_key, s.state) for s in rotation_suggestions(db)] == [
        ("90", "ignored"),
        ("270", "open"),
    ]


@pytest.mark.parametrize("origin", ["manual", "accepted", "merged"])
def test_a_confirmed_rotation_is_never_touched(db: Session, side: PhotoSide, origin: str) -> None:
    assert side.photo_id is not None
    set_origin(db, side.photo_id, "front.rotation", origin, None)
    suggest(db, side, 90)
    assert rotation_suggestions(db) == []


def test_an_auto_or_unknown_origin_may_be_suggested_over(db: Session, side: PhotoSide) -> None:
    assert side.photo_id is not None
    set_origin(db, side.photo_id, "front.rotation", "auto", None)
    suggest(db, side, 90)
    assert len(rotation_suggestions(db)) == 1


def test_each_side_kind_has_its_own_origin(db: Session, side: PhotoSide) -> None:
    assert side.photo_id is not None
    back = back_of(db, side)
    set_origin(db, side.photo_id, "front.rotation", "manual", None)
    suggest(db, back, 180)
    (found,) = rotation_suggestions(db)
    assert found.side_id == back.id

    set_origin(db, side.photo_id, "back.rotation", "manual", None)
    suggest(db, back, 90)
    assert len(rotation_suggestions(db)) == 1


def test_a_new_value_replaces_the_open_suggestion(db: Session, side: PhotoSide) -> None:
    suggest(db, side, 90)
    suggest(db, side, 180)

    assert [(s.value_key, s.state) for s in rotation_suggestions(db)] == [
        ("90", "replaced"),
        ("180", "open"),
    ]


def test_the_same_value_keeps_the_open_suggestion(db: Session, side: PhotoSide) -> None:
    suggest(db, side, 90)
    (first,) = rotation_suggestions(db)

    suggest(db, side, 90)

    assert [s.id for s in rotation_suggestions(db)] == [first.id]


def test_an_open_suggestion_ends_when_the_analysis_no_longer_asks_for_it(
    db: Session, side: PhotoSide
) -> None:
    suggest(db, side, 90)
    suggest(db, side, 90, 0.3)
    assert [s.state for s in rotation_suggestions(db)] == ["replaced"]

    suggest(db, side, 90)
    side.rotation = 90
    suggest(db, side, 90)
    assert [s.state for s in rotation_suggestions(db)] == ["replaced", "replaced"]


def test_other_sides_and_decided_suggestions_are_left_alone(db: Session, side: PhotoSide) -> None:
    back = back_of(db, side)
    suggest(db, back, 90)
    suggest(db, side, 180)
    rotation_suggestions(db)[0].state = "accepted"
    db.commit()

    suggest(db, side, 270)

    assert [(s.side_id, s.state) for s in rotation_suggestions(db)] == [
        (back.id, "accepted"),
        (side.id, "replaced"),
        (side.id, "open"),
    ]


# --- queueing --------------------------------------------------------------------------------


def jobs(db: Session) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type == "orientation.detect")))


def queue_for(db: Session, side: PhotoSide, settings: Settings) -> list[Job]:
    schedule.enqueue_orientation(db, side, settings.orientation_model)
    db.commit()
    return jobs(db)


def test_a_front_and_a_back_of_a_visible_photo_are_queued_once(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    back = back_of(db, side)
    for _ in range(2):
        queue_for(db, side, settings)
        queue_for(db, back, settings)

    found = jobs(db)
    assert {j.dedupe_key for j in found} == {
        f"orientation:{side.id}:0:{orientation_model.MODEL_REVISION}",
        f"orientation:{back.id}:0:{orientation_model.MODEL_REVISION}",
    }
    assert {j.priority for j in found} == {Priority.AI}
    assert {j.type for j in found} == {"orientation.detect"}  # no `ai.` prefix: the main loop
    assert {j.payload["side_id"] for j in found} == {str(side.id), str(back.id)}
    assert all(j.payload["edit_version"] == 0 for j in found)


def test_a_new_edit_version_is_queued_again(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    queue_for(db, side, settings)
    side.edit_version = 1
    assert len(queue_for(db, side, settings)) == 2


def test_nothing_is_queued_without_a_model_file(
    db: Session, side: PhotoSide, settings: Settings
) -> None:
    assert queue_for(db, side, settings) == []


def test_only_sides_of_a_visible_photo_front_or_back(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    for kind, photo_id in (("pending", None), ("envelope", None)):
        loose = make_side(make_source(db), 0, kind=kind, photo_id=photo_id)
        db.add(loose)
        db.commit()
        assert queue_for(db, loose, settings) == []
    photo = db.get_one(Photo, side.photo_id)
    photo.visible = False
    db.commit()
    assert queue_for(db, side, settings) == []
    photo.visible, photo.deleted_at = True, photo.created_at
    db.commit()
    assert queue_for(db, side, settings) == []


def test_a_confirmed_rotation_is_not_queued(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    assert side.photo_id is not None
    set_origin(db, side.photo_id, "front.rotation", "manual", None)
    assert queue_for(db, side, settings) == []
    assert len(queue_for(db, back_of(db, side), settings)) == 1


def test_a_side_with_a_reading_for_this_version_is_not_queued(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    reading_for(db, side)
    db.commit()
    assert queue_for(db, side, settings) == []
    side.edit_version = 1
    assert len(queue_for(db, side, settings)) == 1


def test_a_reading_of_another_model_leads_to_a_new_job(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    reading_for(db, side, revision="an-older-revision")
    db.commit()

    (job,) = queue_for(db, side, settings)

    assert job.dedupe_key == f"orientation:{side.id}:0:{orientation_model.MODEL_REVISION}"


def test_the_search_queues_a_side_whose_reading_is_of_another_model(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    reading_for(db, side, revision="an-older-revision")
    reading_for(db, back_of(db, side))
    db.commit()

    pairs.search_job({})

    assert [j.payload["side_id"] for j in jobs(db)] == [str(side.id)]


def test_a_version_that_failed_for_good_is_not_queued_again(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    (job,) = queue_for(db, side, settings)
    job.state = "failed"
    db.commit()
    assert [j.state for j in queue_for(db, side, settings)] == ["failed"]


def test_a_finished_render_queues_the_orientation(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    from umseitig.models import SourceFile

    file = db.get_one(SourceFile, side.source_file_id)
    previews.render_job(
        {
            "relpath": file.stored_relpath,
            "side_id": str(side.id),
            "edit_version": 0,
            "media_type": file.media_type,
        }
    )
    assert [j.dedupe_key for j in jobs(db)] == [
        f"orientation:{side.id}:0:{orientation_model.MODEL_REVISION}"
    ]


def test_the_search_queues_the_sides_that_lack_a_reading(
    db: Session, side: PhotoSide, settings: Settings, model: Path
) -> None:
    back = back_of(db, side)
    reading_for(db, back)
    db.commit()

    pairs.search_job({})
    pairs.search_job({})

    assert [j.dedupe_key for j in jobs(db)] == [
        f"orientation:{side.id}:0:{orientation_model.MODEL_REVISION}"
    ]


def test_the_search_leaves_confirmed_rotations_out_of_its_query(
    db: Session, side: PhotoSide, model: Path
) -> None:
    assert side.photo_id is not None
    back = back_of(db, side)
    set_origin(db, side.photo_id, "front.rotation", "manual", None)
    db.commit()

    schedule.enqueue_missing_orientations(db, model)
    assert [j.payload["side_id"] for j in jobs(db)] == [str(back.id)]  # the front is not looked at

    db.execute(delete(Job))
    set_origin(db, side.photo_id, "front.rotation", "auto", None)
    set_origin(db, side.photo_id, "back.rotation", "merged", None)
    db.commit()
    schedule.enqueue_missing_orientations(db, model)
    assert [j.payload["side_id"] for j in jobs(db)] == [str(side.id)]


def test_the_search_queues_many_sides_with_a_bounded_number_of_queries(
    db: Session,
    side: PhotoSide,
    model: Path,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for n in range(12):
        photo = add_photo(
            db,
            settings,
            save(Image.new("RGB", (60, 40), (n, 0, 0)), tmp_path, f"m{n}.png"),
            back=True,
        )
    db.add(
        Job(
            type="orientation.detect",
            payload={},
            priority=Priority.AI,
            dedupe_key=f"orientation:{front_of(db, photo).id}:0:{orientation_model.MODEL_REVISION}",
            state="failed",
        )
    )
    db.commit()
    monkeypatch.setattr(schedule, "CHUNK", 5)
    statements: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        schedule.enqueue_missing_orientations(db, model)
    finally:
        event.remove(engine, "before_cursor_execute", count)

    queued = [j for j in jobs(db) if j.state == "queued"]
    assert len(queued) == 25  # 13 photos with front and back, but not the one that failed
    reads = [s for s in statements if not s.lstrip().startswith("INSERT")]
    assert len(reads) <= 4  # the sides and the open keys, not a few per side


def test_a_job_queued_meanwhile_does_not_fail_the_search(
    db: Session, side: PhotoSide, model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    back = back_of(db, side)
    key = f"orientation:{back.id}:0:{orientation_model.MODEL_REVISION}"
    db.add(Job(type="orientation.detect", payload={}, priority=Priority.AI, dedupe_key=key))
    db.commit()
    # the search read the open keys before this job was there
    with monkeypatch.context() as patch:
        patch.setattr(db, "scalars", lambda *args, **kwargs: iter(()))
        schedule.enqueue_missing_orientations(db, model)

    queued = sorted(j.dedupe_key or "" for j in jobs(db))
    assert queued == sorted([key, f"orientation:{side.id}:0:{orientation_model.MODEL_REVISION}"])


def test_the_search_does_not_queue_without_a_model_file(db: Session, side: PhotoSide) -> None:
    pairs.search_job({})
    assert jobs(db) == []


def test_the_job_is_registered_for_the_worker() -> None:
    from umseitig.jobs import worker  # noqa: F401

    assert registry.get("orientation.detect") is orientation.orientation_job


# --- the job ---------------------------------------------------------------------------------


class FakeChild:
    """Replaces the child process: records the functions it was asked to run, answers fixed."""

    def __init__(self) -> None:
        self.funcs: list[Callable[..., Any]] = []
        self.answer = {"rotation": 90, "confidence": 0.97}

    def __call__(self, func: Callable[..., Any], *args: Any, timeout: float = 0) -> dict[str, Any]:
        self.funcs.append(func)
        return self.answer


@pytest.fixture
def child(monkeypatch: pytest.MonkeyPatch) -> FakeChild:
    fake = FakeChild()
    monkeypatch.setattr(orientation, "run_in_child", fake)
    return fake


def run_job(side: PhotoSide, version: int | None = None) -> None:
    orientation.orientation_job(
        {"side_id": str(side.id), "edit_version": side.edit_version if version is None else version}
    )


def readings(db: Session) -> list[Reading]:
    db.expire_all()
    return list(db.scalars(select(Reading).where(Reading.task == "orientation")))


def test_the_job_stores_the_reading_and_suggests(
    db: Session, side: PhotoSide, model: Path, child: FakeChild
) -> None:
    run_job(side)

    (row,) = readings(db)
    assert (row.side_id, row.reader_slot, row.model, row.edit_version) == (
        side.id,
        None,
        orientation_model.MODEL_NAME,
        0,
    )
    assert row.model_version == orientation_model.MODEL_REVISION
    assert row.result == {"rotation": 90, "confidence": 0.97}
    assert row.error is None and row.duration_ms is not None
    (found,) = rotation_suggestions(db)
    assert found.value == {"rotation": 90} and found.reading_ids == [str(row.id)]
    assert child.funcs == [orientation._detect]


class FakeOnnxFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Stands in for onnxruntime and notes what the environment and the calls were."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def find_spec(self, name: str, path: Any, target: Any = None) -> Any:
        return importlib.util.spec_from_loader(name, self) if name == "onnxruntime" else None

    def create_module(self, spec: Any) -> None:
        return None

    def exec_module(self, module: Any) -> None:
        events = self.events
        events.append(
            f"import with ORT_DISABLE_TELEMETRY={os.environ.get('ORT_DISABLE_TELEMETRY')}"
        )

        class Options:
            intra_op_num_threads = 0

        class Session:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                events.append("session")

            def run(self, names: None, feed: dict[str, np.ndarray]) -> list[Any]:
                return [np.array([[1.0, 0.0, 0.0, 0.0]], np.float32)]

        module.disable_telemetry_events = lambda: events.append("disable_telemetry_events")
        module.set_default_logger_severity = lambda level: None
        module.SessionOptions = Options
        module.InferenceSession = Session


def test_the_child_turns_telemetry_off_before_it_creates_a_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    finder = FakeOnnxFinder()
    # set and delete, so that the teardown puts back what was there, or nothing
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    del sys.modules["onnxruntime"]
    monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    image = tmp_path / "side.png"
    Image.new("RGB", (60, 40)).save(image)

    found = orientation._detect(tmp_path / "model.onnx", image, "image/png", 0, 1_000_000, None)

    assert finder.events == [
        "import with ORT_DISABLE_TELEMETRY=1",
        "disable_telemetry_events",
        "session",
    ]
    assert found["rotation"] == 0


def test_the_job_without_a_model_file_does_nothing_and_says_so(
    db: Session, side: PhotoSide, child: FakeChild, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=orientation.log.name):
        run_job(side)

    assert child.funcs == []
    assert readings(db) == [] and rotation_suggestions(db) == []
    assert "orientation model" in caplog.text


def test_the_job_leaves_a_confirmed_rotation_alone_without_running_the_model(
    db: Session, side: PhotoSide, model: Path, child: FakeChild
) -> None:
    assert side.photo_id is not None
    set_origin(db, side.photo_id, "front.rotation", "accepted", None)
    db.commit()

    run_job(side)

    assert child.funcs == [] and readings(db) == []


def test_the_job_skips_a_stale_version_a_purged_side_and_a_trashed_photo(
    db: Session, side: PhotoSide, model: Path, child: FakeChild
) -> None:
    run_job(side, version=7)
    orientation.orientation_job({"side_id": str(UUID(int=5)), "edit_version": 0})
    db.execute(update(Photo).where(Photo.id == side.photo_id).values(deleted_at=Photo.created_at))
    db.commit()
    run_job(side)

    assert child.funcs == [] and readings(db) == []


def test_the_job_drops_its_result_when_the_side_changed_meanwhile(
    db: Session, side: PhotoSide, model: Path, child: FakeChild, monkeypatch: pytest.MonkeyPatch
) -> None:
    def edit_while_running(
        func: Callable[..., Any], *args: Any, timeout: float = 0
    ) -> dict[str, Any]:
        with Session(db.get_bind()) as other:
            other.execute(update(PhotoSide).where(PhotoSide.id == side.id).values(edit_version=1))
            other.commit()
        return child.answer

    monkeypatch.setattr(orientation, "run_in_child", edit_while_running)

    run_job(side)

    assert readings(db) == [] and rotation_suggestions(db) == []


def test_a_low_confidence_is_still_stored_as_a_reading(
    db: Session, side: PhotoSide, model: Path, child: FakeChild
) -> None:
    child.answer["confidence"] = 0.4

    run_job(side)

    assert [r.result for r in readings(db)] == [{"rotation": 90, "confidence": 0.4}]
    assert rotation_suggestions(db) == []


# --- packaging -------------------------------------------------------------------------------


def test_the_dockerfile_pins_the_model_the_code_expects() -> None:
    text = (REPO / "Dockerfile").read_text()
    assert orientation_model.MODEL_URL in text
    assert f"sha256:{orientation_model.MODEL_SHA256}" in text
    assert orientation_model.MODEL_REVISION in orientation_model.MODEL_URL
    assert "/app/models/orientation.onnx" in text
    assert str(Settings(secret_key="t" * 32).orientation_model) == "/app/models/orientation.onnx"


def test_the_notice_credits_the_pinned_model() -> None:
    text = (REPO / "NOTICE").read_text()
    assert orientation_model.MODEL_NAME in text and orientation_model.MODEL_REVISION in text
    assert "Apache-2.0" in text and "onnxruntime" in text


def test_the_ci_workflow_caches_and_requires_the_model() -> None:
    text = (REPO / ".github/workflows/ci.yaml").read_text()
    assert f"orientation-model-{orientation_model.MODEL_SHA256}" in text
    assert "UMSEITIG_TEST_REQUIRE_MODELS" in text
    assert "UMSEITIG_TEST_MODELS_CACHE" in text


def test_a_download_lands_complete_or_not_at_all(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"model bytes")
    target = tmp_path / "orientation.onnx"

    assert download(source.as_uri(), target)
    assert target.read_bytes() == b"model bytes"
    assert not list(tmp_path.glob("*.part"))

    assert not download((tmp_path / "missing").as_uri(), tmp_path / "other.onnx")
    assert list(tmp_path.glob("other*")) == []


def test_a_cut_download_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Cut:
        def __enter__(self) -> Cut:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self, _: int = -1) -> bytes:
            raise http.client.IncompleteRead(b"half", 100)

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_, **__: Cut())
    target = tmp_path / "orientation.onnx"

    assert not download("https://example.invalid/model", target)
    assert list(tmp_path.glob("orientation*")) == []


# --- the real model --------------------------------------------------------------------------


def download(url: str, path: Path) -> bool:
    """Fetches the url to the path through a `.part` file; False if the transfer fails."""
    part = path.with_name(f"{path.name}.part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, part.open("wb") as out:  # noqa: S310
            shutil.copyfileobj(response, out)
        part.replace(path)
    except OSError, http.client.HTTPException:  # a cut transfer raises IncompleteRead
        part.unlink(missing_ok=True)
        return False
    return True


@pytest.fixture(scope="module")
def real_model() -> Path:
    path = MODELS_CACHE / "orientation.onnx"
    if not path.is_file():
        MODELS_CACHE.mkdir(parents=True, exist_ok=True)
        if not download(orientation_model.MODEL_URL, path):
            message = "the orientation model cannot be downloaded"
            if REQUIRE_MODELS:
                pytest.fail(message)
            pytest.skip(f"{message} (offline)")
    if hashlib.sha256(path.read_bytes()).hexdigest() != orientation_model.MODEL_SHA256:
        path.unlink()
        pytest.fail("the orientation model does not match its pinned sha256")
    return path


def document_page() -> Image.Image:
    page = np.full((900, 640, 3), 245, np.uint8)
    cv2.putText(page, "Annual report", (60, 110), cv2.FONT_HERSHEY_DUPLEX, 1.6, (20, 20, 20), 3)
    for row in range(14):
        text = "The quick brown fox jumps over the lazy dog " + "lorem ipsum " * (row % 3)
        cv2.putText(
            page, text[:48], (60, 200 + row * 45), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (30,) * 3, 1
        )
    return Image.fromarray(page)


def landscape() -> Image.Image:
    image = np.zeros((480, 640, 3), np.uint8)
    for y in range(300):
        image[y] = (60 + y // 3, 130 + y // 4, 235 - y // 6)  # sky, light at the horizon
    image[300:] = (70, 130, 60)  # grass
    cv2.circle(image, (520, 80), 40, (250, 240, 140), -1)  # sun
    cv2.rectangle(image, (200, 220), (360, 330), (150, 90, 60), -1)  # house
    cv2.fillPoly(image, [np.array([(185, 220), (275, 150), (375, 220)])], (140, 40, 40))  # roof
    cv2.rectangle(image, (260, 270), (300, 330), (60, 40, 20), -1)  # door
    return Image.fromarray(image)


def turn_clockwise(image: Image.Image, degrees: int) -> Image.Image:
    return image.rotate(-degrees, expand=True) if degrees else image


@pytest.mark.parametrize("scene", [document_page, landscape], ids=["document", "landscape"])
def test_the_real_model_finds_the_turn_of_a_scene(
    scene: Callable[[], Image.Image], real_model: Path
) -> None:
    import onnxruntime

    session = onnxruntime.InferenceSession(str(real_model))
    for turned in (0, 90, 180, 270):
        found = detect(session, turn_clockwise(scene(), turned))
        assert found.rotation == (360 - turned) % 360, (turned, found)
        assert found.confidence >= orientation.MIN_CONFIDENCE


def test_the_real_model_runs_in_the_child_on_a_stored_side(
    db: Session, settings: Settings, real_model: Path, tmp_path: Path
) -> None:
    settings.orientation_model = real_model
    photo = add_photo(db, settings, save(turn_clockwise(landscape(), 90), tmp_path, "a.png"))
    side = front_of(db, photo)

    run_job(side)

    (row,) = readings(db)
    assert row.result is not None and row.result["rotation"] == 270
    (found,) = rotation_suggestions(db)
    assert found.value == {"rotation": 270}


def test_the_real_model_sees_the_crop_but_not_the_users_rotation(
    db: Session, settings: Settings, real_model: Path, tmp_path: Path
) -> None:
    framed = Image.new("RGB", (900, 700), (230, 230, 230))
    framed.paste(landscape(), (100, 100))
    settings.orientation_model = real_model
    photo = add_photo(db, settings, save(turn_clockwise(framed, 180), tmp_path, "a.png"))
    side = front_of(db, photo)
    side.rotation = 90  # a user's turn must not change what the model sees
    # the landscape in the turned file: x 160..800, y 120..600 of 900 x 700
    left, top, right, bottom = 160 / 900, 120 / 700, 800 / 900, 600 / 700
    side.crop = [[left, top], [right, top], [right, bottom], [left, bottom]]
    db.commit()

    run_job(side)

    (found,) = rotation_suggestions(db)
    assert found.value == {"rotation": 180}
