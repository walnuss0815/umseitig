import base64
import io
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import Engine, event, select, update
from sqlalchemy.orm import Session

from tests.modelhelpers import BACK_ANSWER, MODEL, FakeModel, add_photo, add_reader, add_side
from umseitig.ai import client, prompts, read, readers, readers_config, schedule
from umseitig.config import Settings
from umseitig.jobs import queue, registry
from umseitig.jobs.queue import RetryLater
from umseitig.jobs.worker import run_ai_worker
from umseitig.models import (
    AiReader,
    Album,
    AppSetting,
    CustomPlace,
    Job,
    Photo,
    PhotoSide,
    Reading,
    SourceFile,
)
from umseitig.storage import previews
from umseitig.storage.originals import store_original
from umseitig.storage.previews import apply_edits


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(client, "TRANSPORT", fake.transport)
    monkeypatch.setattr(read, "get_settings", lambda: settings)
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    return fake


def payload(side: PhotoSide, slot: str = "reader_1", **extra: Any) -> dict[str, Any]:
    return {"side_id": str(side.id), "edit_version": side.edit_version, "reader": slot} | extra


def run(task: str, side: PhotoSide, slot: str = "reader_1", **extra: Any) -> None:
    registry.get(f"ai.read_{task}")(payload(side, slot, **extra))


def readings(db: Session) -> list[Reading]:
    db.expire_all()
    return list(db.scalars(select(Reading).order_by(Reading.created_at)))


def ai_jobs(db: Session) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type.like("ai.%")).order_by(Job.type)))


@contextmanager
def statements(db: Session) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        seen.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", record)


def jpeg_size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG"
        return image.size


# --- input -----------------------------------------------------------------------------------


def test_input_is_scaled_to_the_long_edge(db: Session, settings: Settings) -> None:
    side = add_side(db, settings, "back", None, size=(4000, 3000))
    path = settings.data_dir / db.get_one(SourceFile, side.source_file_id).stored_relpath  # type: ignore[operator]
    for edge, expected in ((2048, (2048, 1536)), (1600, (1600, 1200)), (5000, (4000, 3000))):
        data = read.render_input(path, "image/jpeg", 0, 10**9, 0, None, edge)
        assert jpeg_size(data) == expected


def test_input_is_rotated_and_cropped(db: Session, settings: Settings) -> None:
    side = add_side(db, settings, "back", None, size=(800, 600))
    file = db.get_one(SourceFile, side.source_file_id)
    path = settings.data_dir / str(file.stored_relpath)
    assert jpeg_size(read.render_input(path, "image/jpeg", 0, 10**9, 90, None, 2048)) == (600, 800)
    half = [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0], [0.0, 1.0]]
    assert jpeg_size(read.render_input(path, "image/jpeg", 0, 10**9, 0, half, 2048)) == (400, 600)


def test_input_is_upright_by_exif(db: Session, settings: Settings, tmp_path: Any) -> None:

    image = Image.new("RGB", (300, 400), (1, 2, 3))
    exif = Image.Exif()
    exif[0x0112] = 6
    source = tmp_path / "e.jpg"
    image.save(source, exif=exif)
    stored = store_original(settings.data_dir, source, max_bytes=1 << 30)
    data = read.render_input(
        settings.data_dir / stored.relpath, "image/jpeg", 0, 10**9, 0, None, 2048
    )
    assert jpeg_size(data) == (400, 300)


# --- jobs ------------------------------------------------------------------------------------


def test_back_reading_is_stored_with_everything_needed(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    run("back", back)
    (reading,) = readings(db)
    assert reading.side_id == back.id
    assert reading.task == "back"
    assert reading.reader_slot == "reader_1"
    assert reading.model == MODEL
    assert reading.model_version is None  # the fake offers no version
    assert reading.prompt_version == prompts.BACK.version("German")
    assert reading.edit_version == back.edit_version
    assert reading.result == BACK_ANSWER
    assert reading.raw_response == json.dumps(BACK_ANSWER)
    assert reading.error is None
    assert reading.input_edge == 2048
    assert reading.duration_ms is not None and reading.duration_ms >= 0
    # the image sent is a JPEG at the long edge setting
    url = fake.chats[0]["messages"][0]["content"][0]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")


def test_the_reader_gets_at_most_200_known_places_newest_first(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(210):
        db.add(
            CustomPlace(
                name=f"Place {i:03d}",
                aliases=[],
                latitude=1.0,
                longitude=2.0,
                updated_at=start + timedelta(minutes=i),
            )
        )
    _, _, back = add_photo(db, settings)
    add_reader(db)
    run("back", back)
    text = fake.chats[0]["messages"][0]["content"][1]["text"]
    assert "- Place 209" in text
    assert "- Place 010" in text
    assert not any(f"- Place {i:03d}\n" in text + "\n" for i in range(10))
    assert readings(db)[0].prompt_version == "back-2"


def test_model_version_comes_from_the_server(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    fake.models[0]["created"] = "1700000000"
    _, _, back = add_photo(db, settings)
    add_reader(db)
    run("back", back)
    assert readings(db)[0].model_version == "1700000000"


def test_image_size_is_a_setting(db: Session, settings: Settings, fake: FakeModel) -> None:

    db.add(AppSetting(key="ai.image_long_edge", value=1000))
    photo = Photo(visible=True)
    db.add(photo)
    db.flush()
    back = add_side(db, settings, "back", photo, size=(3000, 2000))
    db.commit()
    add_reader(db)
    run("back", back)

    url = fake.chats[0]["messages"][0]["content"][0]["image_url"]["url"]
    assert jpeg_size(base64.b64decode(url.split(",", 1)[1])) == (1000, 667)
    assert readings(db)[0].input_edge == 1000


def test_front_reading_uses_the_content_language(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, front, _ = add_photo(db, settings)
    add_reader(db)
    fake.answers = ['{"caption": "Zwei Kinder", "date_stamp_text": "JUN 74"}']
    run("front", front)
    (reading,) = readings(db)
    assert reading.task == "front"
    assert reading.result == {"caption": "Zwei Kinder", "date_stamp_text": "JUN 74"}
    assert reading.prompt_version == prompts.FRONT.version("German")
    assert "in German" in fake.chats[0]["messages"][0]["content"][1]["text"]


def test_envelope_reading(db: Session, settings: Settings, fake: FakeModel) -> None:
    album = Album(name="A")
    db.add(album)
    db.flush()
    envelope = add_side(db, settings, "envelope", None)
    album.envelope_side_id = envelope.id
    db.commit()
    add_reader(db)
    fake.answers = [
        '{"text": "Sommer 1974", "period_text": "Sommer 1974", "places": [], "notes": null}'
    ]
    run("envelope", envelope)
    (reading,) = readings(db)
    assert (reading.task, reading.error) == ("envelope", None)


def test_invalid_answers_leave_a_reading_with_an_error(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    fake.answers = ["nonsense", "{}"]
    run("back", back)  # does not raise: nothing to retry
    (reading,) = readings(db)
    assert reading.result is None
    assert reading.error == "schema_mismatch"
    assert reading.raw_response == "{}"


def test_readings_are_only_added(db: Session, settings: Settings, fake: FakeModel) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    run("back", back)
    run("back", back, again=True)
    assert len(readings(db)) == 2


def test_a_done_reading_is_not_repeated_without_again(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    run("back", back)
    run("back", back)
    assert len(readings(db)) == 1
    assert len(fake.chats) == 1


@pytest.mark.parametrize("what", ["no_reader", "disabled", "stale", "hidden", "trashed", "gone"])
def test_job_that_no_longer_applies_does_nothing(
    db: Session, settings: Settings, fake: FakeModel, what: str
) -> None:
    photo, _, back = add_photo(db, settings)
    if what != "no_reader":
        add_reader(db, enabled=what != "disabled")
    old = payload(back)
    if what == "stale":
        back.edit_version += 1
    if what == "hidden":
        photo.visible = False
    if what == "trashed":
        photo.deleted_at = datetime.now(UTC)
    if what == "gone":
        old["side_id"] = str(UUID(int=5))
    db.commit()
    registry.get("ai.read_back")(old)
    assert readings(db) == []
    assert fake.chats == []


def test_offline_server_holds_the_reader_back(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    fake.online = False
    with pytest.raises(RetryLater) as retry:
        run("back", back)
    assert retry.value.delay == readers.FIRST_DELAY
    assert readings(db) == []
    db.expire_all()
    reader = db.query(AiReader).one()
    assert reader.failures == 1
    assert reader.next_try_at is not None
    assert reader.last_error


def test_loading_server_holds_the_reader_back(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    fake.chat_status = 503
    with pytest.raises(RetryLater):
        run("back", back)
    fake.chat_status = 200
    run("back", back)
    db.expire_all()
    reader = db.query(AiReader).one()
    assert (reader.failures, reader.next_try_at, reader.last_error) == (0, None, None)
    assert reader.last_seen_at is not None
    assert len(readings(db)) == 1


def test_jobs_wait_while_the_server_is_off_and_continue_by_themselves(
    db: Session,
    settings: Settings,
    fake: FakeModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(readers, "FIRST_DELAY", timedelta(seconds=0.4))
    photo, front, back = add_photo(db, settings)
    add_reader(db)
    schedule.enqueue_readings(db, [front.id, back.id])
    db.commit()
    fake.online = False
    stop = threading.Event()
    thread = threading.Thread(
        target=run_ai_worker, args=(settings,), kwargs={"stop": stop, "idle_sleep": 0.05}
    )
    thread.start()
    try:
        deadline = time.monotonic() + 30
        # more than one try, with the delay growing
        while fake.attempts < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        # a job is `running` while it makes its try: wait until it is held back again
        states: set[str] = set()
        while time.monotonic() < deadline:
            assert readings(db) == []
            states = {j.state for j in ai_jobs(db)}
            assert states <= {"queued", "running"}
            if states == {"queued"}:
                break
            time.sleep(0.02)
        assert states == {"queued"}
        assert db.query(AiReader).one().next_try_at is not None
        fake.online = True
        while len(readings(db)) < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop.set()
        thread.join(30)
    assert sorted(r.task for r in readings(db)) == ["back", "front"]
    assert {j.state for j in ai_jobs(db)} == {"done"}
    assert all(j.attempts == 1 for j in ai_jobs(db))


# --- scheduling ------------------------------------------------------------------------------


def test_enqueue_per_side_and_reader(db: Session, settings: Settings) -> None:
    _, front, back = add_photo(db, settings)
    add_reader(db)
    add_reader(db, "reader_2")
    assert schedule.enqueue_readings(db, [front.id, back.id]) == 4
    db.commit()
    jobs = ai_jobs(db)
    assert sorted((j.type, j.payload["reader"]) for j in jobs) == [
        ("ai.read_back", "reader_1"),
        ("ai.read_back", "reader_2"),
        ("ai.read_front", "reader_1"),
        ("ai.read_front", "reader_2"),
    ]
    assert {j.priority for j in jobs} == {queue.Priority.AI}
    assert all(j.payload["edit_version"] == 0 for j in jobs)
    # once per side, reader and edit version
    assert schedule.enqueue_readings(db, [front.id, back.id]) == 0


def test_no_reader_no_job(db: Session, settings: Settings) -> None:
    _, front, back = add_photo(db, settings)
    add_reader(db, enabled=False)
    assert schedule.enqueue_readings(db, [front.id, back.id]) == 0


def test_hidden_trashed_and_loose_sides_are_not_read(db: Session, settings: Settings) -> None:

    add_reader(db)
    _, hidden_front, hidden_back = add_photo(db, settings, visible=False)
    trashed, trashed_front, _ = add_photo(db, settings)
    trashed.deleted_at = datetime.now(UTC)
    waiting_back = add_side(db, settings, "back", None)
    pending = add_side(db, settings, "pending", None)
    db.commit()
    ids = [hidden_front.id, hidden_back.id, trashed_front.id, waiting_back.id, pending.id]
    assert schedule.enqueue_readings(db, ids) == 0


def test_a_new_edit_version_is_read_again(db: Session, settings: Settings) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    schedule.enqueue_readings(db, [back.id])
    back.edit_version = 1
    db.commit()
    assert schedule.enqueue_readings(db, [back.id]) == 1


def test_sides_with_a_reading_are_skipped_unless_again(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    run("back", back)
    assert schedule.enqueue_readings(db, [back.id]) == 0
    assert schedule.enqueue_readings(db, [back.id], again=True) == 1


def test_envelope_of_an_album_is_read(db: Session, settings: Settings) -> None:
    add_reader(db)
    album = Album(name="A")
    db.add(album)
    db.flush()
    loose = add_side(db, settings, "envelope", None)
    assert schedule.enqueue_readings(db, [loose.id]) == 0
    album.envelope_side_id = loose.id
    assert schedule.enqueue_readings(db, [loose.id]) == 1
    (job,) = ai_jobs(db)
    assert job.type == "ai.read_envelope"


def test_render_queues_the_readings(db: Session, settings: Settings, fake: FakeModel) -> None:
    _, front, back = add_photo(db, settings)
    add_reader(db)
    for side in (front, back):
        previews.render_job(
            {
                "relpath": db.get_one(SourceFile, side.source_file_id).stored_relpath,
                "side_id": str(side.id),
                "edit_version": side.edit_version,
            }
        )
    assert sorted(j.type for j in ai_jobs(db)) == ["ai.read_back", "ai.read_front"]


def test_an_automatic_crop_queues_the_readings_of_the_new_picture(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    stored = db.get_one(SourceFile, back.source_file_id).stored_relpath
    previews.render_job(
        {"relpath": stored, "side_id": str(back.id), "edit_version": back.edit_version}
    )
    previews.rerender(db, back)  # what the crop detection does after it stored a crop
    db.commit()
    previews.render_job(
        {"relpath": stored, "side_id": str(back.id), "edit_version": back.edit_version}
    )
    assert sorted(j.payload["edit_version"] for j in ai_jobs(db) if j.type == "ai.read_back") == [
        0,
        1,
    ]


def test_render_of_a_hidden_photo_queues_nothing_until_it_is_shown(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    photo, _, back = add_photo(db, settings, visible=False)
    add_reader(db)
    previews.render_job(
        {
            "relpath": db.get_one(SourceFile, back.source_file_id).stored_relpath,
            "side_id": str(back.id),
            "edit_version": 0,
        }
    )
    assert ai_jobs(db) == []
    schedule.enqueue_photo_readings(db, [photo.id])
    assert photo.visible is False
    assert ai_jobs(db) == []
    photo.visible = True
    schedule.enqueue_photo_readings(db, [photo.id])
    assert sorted(j.type for j in ai_jobs(db)) == ["ai.read_back", "ai.read_front"]


# --- readers from the configuration ----------------------------------------------------------


def stored_reader(db: Session) -> AiReader | None:
    db.commit()
    db.expire_all()
    return db.query(AiReader).one_or_none()


def test_configured_reader_is_stored_and_kept_in_step(db: Session, settings: Settings) -> None:
    config = settings.model_copy(update={"model_url": "http://models:8080/v1", "model_name": "a"})
    readers_config.sync_config_reader(db, config)
    row = stored_reader(db)
    assert row is not None
    assert (row.slot, row.url, row.model, row.enabled, row.from_config) == (
        "reader_1",
        "http://models:8080/v1",
        "a",
        True,
        True,
    )
    readers_config.sync_config_reader(db, config.model_copy(update={"model_name": "b"}))
    row = stored_reader(db)
    assert row is not None and row.model == "b"
    readers_config.sync_config_reader(db, settings)  # configuration gone
    assert stored_reader(db) is None


def test_configured_reader_uses_the_configured_key(db: Session, settings: Settings) -> None:
    config = settings.model_copy(
        update={
            "model_url": "http://models:8080/v1",
            "model_name": "a",
            "model_api_key": SecretStr("k"),
        }
    )
    readers_config.sync_config_reader(db, config)
    row = stored_reader(db)
    assert row is not None and row.secret is None
    assert readers_config.api_key(config, row) == "k"
    assert (
        readers_config.api_key(config.model_copy(update={"model_api_key": SecretStr("")}), row)
        is None
    )
    assert readers_config.api_key(settings, row) is None


def test_a_reader_saved_in_the_app_is_not_touched(db: Session, settings: Settings) -> None:
    add_reader(db, model="mine")
    config = settings.model_copy(update={"model_url": "http://models:8080/v1", "model_name": "a"})
    readers_config.sync_config_reader(db, config)
    readers_config.sync_config_reader(db, settings)
    db.commit()
    db.expire_all()
    row = db.query(AiReader).one()
    assert (row.model, row.from_config) == ("mine", False)


def test_a_job_that_failed_for_good_is_not_queued_again(db: Session, settings: Settings) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    schedule.enqueue_readings(db, [back.id])
    db.execute(update(Job).where(Job.type == "ai.read_back").values(state="failed"))
    db.commit()
    assert schedule.enqueue_readings(db, [back.id]) == 0
    assert schedule.enqueue_readings(db, [back.id], again=True) == 1


def test_a_finished_job_without_reading_does_not_block(db: Session, settings: Settings) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db, enabled=False)
    schedule.enqueue_readings(db, [back.id])  # nothing: no reader
    add_reader(db, "reader_2")
    schedule.enqueue_readings(db, [back.id])
    db.execute(update(Job).where(Job.type == "ai.read_back").values(state="done"))
    db.commit()
    assert schedule.enqueue_readings(db, [back.id]) == 1


def test_ai_worker_stores_the_reader_from_the_configuration(
    db: Session, settings: Settings
) -> None:
    config = settings.model_copy(update={"model_url": "http://models:8080/v1", "model_name": "a"})
    stop = threading.Event()
    stop.set()
    run_ai_worker(config, stop=stop)
    row = stored_reader(db)
    assert row is not None and (row.url, row.model, row.from_config) == (
        "http://models:8080/v1",
        "a",
        True,
    )


def test_the_model_is_part_of_the_job_and_the_reading(
    db: Session, settings: Settings, fake: FakeModel
) -> None:
    _, _, back = add_photo(db, settings)
    reader = add_reader(db)
    schedule.enqueue_readings(db, [back.id])
    db.commit()
    run("back", back)
    assert schedule.enqueue_readings(db, [back.id]) == 0
    reader.model = "other"
    db.commit()
    assert schedule.enqueue_readings(db, [back.id]) == 1  # not the same job as for the old model
    db.commit()
    assert len(ai_jobs(db)) == 2
    run("back", back)  # a reading of the old model does not count for the new one
    assert [r.model for r in readings(db)] == [MODEL, "other"]


@pytest.fixture
def library_job(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> Callable[[], None]:
    monkeypatch.setattr(schedule, "get_settings", lambda: settings)
    return lambda: registry.get("readings.enqueue_all")({"slot": "reader_1"})


def library_jobs(db: Session) -> list[Job]:
    db.expire_all()
    return list(db.scalars(select(Job).where(Job.type == "readings.enqueue_all")))


def test_the_library_job_reaches_every_readable_side(
    db: Session, settings: Settings, library_job: Callable[[], None]
) -> None:
    add_photo(db, settings)
    add_photo(db, settings, visible=False)
    add_reader(db)
    library_job()
    assert sorted(j.type for j in ai_jobs(db)) == ["ai.read_back", "ai.read_front"]
    library_job()  # a second run changes nothing
    assert len(ai_jobs(db)) == 2


def test_the_library_job_commits_per_chunk(
    db: Session,
    settings: Settings,
    library_job: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schedule, "CHUNK", 2)
    add_photo(db, settings)
    add_photo(db, settings)
    photo = Photo(visible=True)
    db.add(photo)
    db.flush()
    add_side(db, settings, "back", photo)
    db.commit()
    add_reader(db)
    inserted = 0
    at_commit: list[int] = []

    def insert(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        nonlocal inserted
        inserted += statement.startswith("INSERT INTO job")

    def commit(conn: Any) -> None:
        at_commit.append(inserted)

    event.listen(Engine, "before_cursor_execute", insert)
    event.listen(Engine, "commit", commit)
    try:
        library_job()
    finally:
        event.remove(Engine, "before_cursor_execute", insert)
        event.remove(Engine, "commit", commit)
    assert at_commit == [1, 2, 3]  # each chunk is stored before the next one is read
    assert len(ai_jobs(db)) == 5


def test_the_library_job_skips_open_and_failed_keys(
    db: Session, settings: Settings, library_job: Callable[[], None]
) -> None:
    (_, _, back_1), (_, _, back_2) = add_photo(db, settings), add_photo(db, settings)
    add_reader(db)
    schedule.enqueue_readings(db, [back_1.id, back_2.id])
    db.execute(update(Job).where(Job.dedupe_key.like(f"%{back_2.id}%")).values(state="failed"))
    db.commit()
    library_job()
    assert sorted(j.state for j in ai_jobs(db)) == ["failed", "queued", "queued", "queued"]


def test_a_reader_turned_off_and_on_again_queues_the_library_again(
    db: Session,
    settings: Settings,
    library_job: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schedule, "CHUNK", 2)
    for _ in range(3):
        add_photo(db, settings)
    reader = add_reader(db)
    schedule.schedule_all(db, reader)
    schedule.schedule_all(db, reader)  # nothing changed
    db.commit()
    assert len(library_jobs(db)) == 1
    real = schedule.enqueue_readings
    pages: list[int] = []

    def one_page(*args: Any, **kwargs: Any) -> int:
        if pages:
            raise RuntimeError("the worker stops")
        pages.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(schedule, "enqueue_readings", one_page)
    with pytest.raises(RuntimeError):
        library_job()
    monkeypatch.setattr(schedule, "enqueue_readings", real)
    assert len(ai_jobs(db)) == 2  # the first page only
    reader.enabled = False
    db.flush()
    reader.enabled = True
    db.flush()
    schedule.schedule_all(db, reader)
    db.commit()
    assert len(library_jobs(db)) == 2  # the first job is still open, this is another one
    library_job()
    assert len(ai_jobs(db)) == 6


def test_the_library_job_does_nothing_for_a_reader_that_is_off(
    db: Session,
    settings: Settings,
    library_job: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_photo(db, settings)
    add_reader(db, enabled=False)
    monkeypatch.setattr(schedule, "enqueue_readings", lambda *a, **k: pytest.fail("paged"))
    library_job()


def test_only_one_reader_is_queued_when_asked(db: Session, settings: Settings) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db, "reader_1")
    add_reader(db, "reader_2")
    assert schedule.enqueue_readings(db, [back.id], only="reader_2") == 1
    db.commit()
    (job,) = ai_jobs(db)
    assert job.payload["reader"] == "reader_2"


def test_enqueue_readings_inserts_one_statement_per_chunk(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(schedule, "CHUNK", 2)
    sides = [side for _ in range(3) for side in add_photo(db, settings)[1:]][:5]
    add_reader(db)
    with statements(db) as seen:
        assert schedule.enqueue_readings(db, [s.id for s in sides]) == 5
    assert len([s for s in seen if s.startswith("INSERT INTO job")]) == 3
    assert len(ai_jobs(db)) == 5


def test_again_beside_an_open_job_keeps_one_job(db: Session, settings: Settings) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    assert schedule.enqueue_readings(db, [back.id]) == 1
    assert schedule.enqueue_readings(db, [back.id], again=True) == 1
    db.commit()
    (job,) = ai_jobs(db)
    assert job.state == "queued"
    assert job.payload["side_id"] == str(back.id)


def test_config_reader_queues_the_library(db: Session, settings: Settings) -> None:
    add_photo(db, settings)
    config = settings.model_copy(update={"model_url": "http://models:8080/v1", "model_name": "a"})
    readers_config.sync_config_reader(db, config)
    db.commit()
    assert ai_jobs(db) == []  # the library is queued by a job of its own
    assert len(library_jobs(db)) == 1
    readers_config.sync_config_reader(db, config)  # nothing changed
    db.commit()
    assert len(library_jobs(db)) == 1
    readers_config.sync_config_reader(db, config.model_copy(update={"model_name": "b"}))
    db.commit()
    assert len(library_jobs(db)) == 2


@pytest.mark.parametrize(("error", "counts"), [("schema_mismatch", True), (None, True)])
def test_a_finished_reading_is_not_repeated(
    db: Session, settings: Settings, error: str | None, counts: bool
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    db.add(finished(back, error))
    db.commit()
    assert (schedule.enqueue_readings(db, [back.id]) == 0) is counts


@pytest.mark.parametrize("error", ["timeout", "http_400", "response_too_large"])
def test_a_reading_that_failed_for_a_passing_reason_is_read_again(
    db: Session, settings: Settings, fake: FakeModel, error: str
) -> None:
    _, _, back = add_photo(db, settings)
    add_reader(db)
    db.add(finished(back, error))
    db.commit()
    assert schedule.enqueue_readings(db, [back.id]) == 1
    db.commit()
    run("back", back)  # and the job does not skip itself
    assert len(readings(db)) == 2


def finished(side: PhotoSide, error: str | None) -> Reading:
    return Reading(
        side_id=side.id,
        task=side.kind,
        reader_slot="reader_1",
        model=MODEL,
        prompt_version=prompts.TASKS[side.kind].version("German"),
        edit_version=side.edit_version,
        error=error,
    )


def test_a_huge_scan_is_shrunk_before_it_is_cropped(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    side = add_side(db, settings, "back", None, size=(6000, 4500))
    path = settings.data_dir / str(db.get_one(SourceFile, side.source_file_id).stored_relpath)
    seen: list[tuple[int, int]] = []
    real = apply_edits

    def spy(image: Image.Image, rotation: int, crop: Any) -> Image.Image:
        seen.append(image.size)
        return real(image, rotation, crop)

    monkeypatch.setattr(read, "apply_edits", spy)
    assert jpeg_size(read.render_input(path, "image/jpeg", 0, 10**9, 0, None, 1000)) == (1000, 750)
    assert seen == [(2000, 1500)]  # twice the long edge is left for a crop
    seen.clear()
    read.render_input(path, "image/jpeg", 0, 10**9, 0, None, 4000)
    assert seen == [(6000, 4500)]


def test_a_small_crop_of_a_huge_scan_keeps_the_long_edge(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    side = add_side(db, settings, "back", None, size=(6000, 4500))
    path = settings.data_dir / str(db.get_one(SourceFile, side.source_file_id).stored_relpath)
    quarter = [[0.0, 0.0], [0.25, 0.0], [0.25, 0.25], [0.0, 0.25]]  # 1500 x 1125 pixels
    data = read.render_input(path, "image/jpeg", 0, 10**9, 0, quarter, 1000)
    assert jpeg_size(data) == (1000, 750)
    seen: list[tuple[int, int]] = []

    def spy(image: Image.Image, rotation: int, crop: Any) -> Image.Image:
        seen.append(image.size)
        return apply_edits(image, rotation, crop)

    monkeypatch.setattr(read, "apply_edits", spy)
    whole = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
    read.render_input(path, "image/jpeg", 0, 10**9, 0, whole, 1000)
    assert seen == [(2000, 1500)]
