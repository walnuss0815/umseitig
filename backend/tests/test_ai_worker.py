import signal
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, event, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests import jobhelpers
from umseitig import serve
from umseitig.ai import readers
from umseitig.config import Settings
from umseitig.jobs import queue, worker
from umseitig.jobs.queue import AI_TYPES, Priority, claim, enqueue
from umseitig.models import AiReader, Job

# in the past, so that the loops, which read the clock, find the jobs due
NOW = datetime.now(UTC) - timedelta(minutes=5)
MINUTE = timedelta(minutes=1)


def add(
    db: Session, type: str, payload: dict[str, Any] | None = None, priority: int = Priority.AI
) -> UUID:
    job_id = enqueue(db, type, payload or {}, priority=priority, run_after=NOW)
    db.commit()
    return job_id


def load(db: Session, job_id: UUID) -> Job:
    db.expire_all()
    return db.get_one(Job, job_id)


def add_reader(db: Session, slot: str = "reader_1", **fields: Any) -> AiReader:
    reader = AiReader(slot=slot, url="http://models:8080", model="m", **fields)
    db.add(reader)
    db.commit()
    return reader


# --- claim -----------------------------------------------------------------------------------


def test_claim_takes_only_the_wanted_types(db: Session, engine: Engine) -> None:
    other = add(db, "test.echo", priority=Priority.EXPORT)
    ai = add(db, "ai.read_back", priority=Priority.AI)
    other_ai = add(db, "ai.read_front", priority=Priority.AI + 1)
    first = claim(engine, "w", NOW, types=AI_TYPES)
    second = claim(engine, "w", NOW, types=AI_TYPES)
    assert [first and first.id, second and second.id] == [ai, other_ai]
    assert claim(engine, "w", NOW, types=AI_TYPES) is None
    assert load(db, other).state == "queued"


def test_claim_leaves_the_excluded_types_alone(db: Session, engine: Engine) -> None:
    ai = add(db, "ai.read_back", priority=Priority.IMPORT)  # first in line, but not for this loop
    other = add(db, "test.echo", priority=Priority.MAINTENANCE)
    taken = claim(engine, "w", NOW, exclude_types=AI_TYPES)
    assert taken is not None and taken.id == other
    assert claim(engine, "w", NOW, exclude_types=AI_TYPES) is None
    assert load(db, ai).state == "queued"


def test_a_type_without_star_is_an_exact_name(db: Session, engine: Engine) -> None:
    add(db, "ai.read_back.extra")
    wanted = add(db, "ai.read_back")
    taken = claim(engine, "w", NOW, types=("ai.read_back",))
    assert taken is not None and taken.id == wanted
    assert claim(engine, "w", NOW, types=("ai.read_back",)) is None


def test_a_prefix_is_not_a_pattern(db: Session, engine: Engine) -> None:
    add(db, "abc.job")
    assert claim(engine, "w", NOW, types=("a_*",)) is None
    assert claim(engine, "w", NOW, types=("ai*",)) is None
    assert claim(engine, "w", NOW, types=("ab*",)) is not None


def test_the_filter_also_applies_to_jobs_with_an_expired_lease(db: Session, engine: Engine) -> None:
    ai = add(db, "ai.read_back")
    assert claim(engine, "A", NOW, types=AI_TYPES) is not None
    later = NOW + queue.LEASE + MINUTE
    assert claim(engine, "B", later, exclude_types=AI_TYPES) is None
    taken = claim(engine, "B", later, types=AI_TYPES)
    assert taken is not None and (taken.id, taken.attempts) == (ai, 2)


def test_claim_skips_the_jobs_of_a_waiting_reader(db: Session, engine: Engine) -> None:
    waiting = add(db, "ai.read_back", {"reader": "reader_1"}, priority=Priority.IMPORT)
    other = add(db, "ai.read_back", {"reader": "reader_2"})
    none = add(db, "ai.read_front", {"side_id": "x"})
    ids = [
        c.id
        for c in (claim(engine, "w", NOW, skip_readers={"reader_1"}) for _ in range(3))
        if c is not None
    ]
    assert sorted(ids) == sorted([other, none])
    assert load(db, waiting).state == "queued"
    taken = claim(engine, "w", NOW)
    assert taken is not None and taken.id == waiting


def claimed_types(engine: Engine, **filters: Any) -> set[str]:
    found = set()
    while (job := claim(engine, "w", NOW, **filters)) is not None:
        found.add(job.type)
    return found


ODD_TYPES = ("ai", "ai.", "ai.x", "ai.é", "ai/x", "ai-x", "AI.x", "aix", "a", "b.c", "")
AI_ONES = {"ai.", "ai.x", "ai.é"}


def test_the_range_filter_matches_exactly_the_prefix(db: Session, engine: Engine) -> None:
    for name in ODD_TYPES:
        add(db, name)
    assert claimed_types(engine, types=AI_TYPES) == AI_ONES


def test_the_range_exclusion_is_the_exact_complement(db: Session, engine: Engine) -> None:
    for name in ODD_TYPES:
        add(db, name)
    assert claimed_types(engine, exclude_types=AI_TYPES) == set(ODD_TYPES) - AI_ONES


@contextmanager
def statements(engine: Engine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(_c: Any, _cur: Any, statement: str, *_: Any) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.mark.parametrize(
    "filters",
    [
        {"types": AI_TYPES},
        {"exclude_types": AI_TYPES},
        {"types": AI_TYPES, "skip_readers": {"reader_1"}},
    ],
)
def test_a_claim_that_finds_nothing_takes_no_write_lock(
    db: Session, engine: Engine, filters: dict[str, Any]
) -> None:
    held = {"reader": "reader_1"}
    if "exclude_types" in filters:  # only model jobs are queued, and the loop leaves them
        db.add_all(Job(type="ai.read_back", payload={}, run_after=NOW) for _ in range(300))
    elif "skip_readers" in filters:  # only jobs of the waiting reader are queued
        db.add_all(Job(type="ai.read_back", payload=held, run_after=NOW) for _ in range(300))
    else:  # only other jobs are queued
        db.add_all(Job(type="test.echo", payload={}, run_after=NOW) for _ in range(300))
    db.commit()
    with statements(engine) as seen:
        assert claim(engine, "w", NOW, **filters) is None
    writes = [s for s in seen if s.lstrip().upper().startswith(("BEGIN IMMEDIATE", "UPDATE"))]
    assert writes == []


def test_a_claim_that_finds_nothing_does_not_wait_for_a_writer(
    db: Session, engine: Engine, settings: Settings
) -> None:
    if engine.dialect.name != "sqlite":
        pytest.skip("only SQLite has one write lock")
    add(db, "test.echo")
    with engine.connect() as writer:
        writer.exec_driver_sql("BEGIN IMMEDIATE")
        started = time.monotonic()
        assert claim(engine, "w", NOW, types=AI_TYPES) is None
        assert time.monotonic() - started < 2
        writer.rollback()


def test_an_expired_job_out_of_attempts_is_still_failed_on_an_idle_claim(
    db: Session, engine: Engine
) -> None:
    job_id = add(db, "test.echo")
    now = NOW
    for _ in range(queue.MAX_ATTEMPTS):
        assert claim(engine, "w", now) is not None
        now += queue.LEASE + MINUTE
    assert claim(engine, "w", now, types=AI_TYPES) is None
    assert (load(db, job_id).state, load(db, job_id).error) == ("failed", "lease expired")


# --- reader backoff --------------------------------------------------------------------------


def test_the_delay_grows_from_one_to_fifteen_minutes() -> None:
    assert [readers.retry_delay(n) for n in (0, 1, 2, 3, 4, 5, 6, 40)] == [
        MINUTE,
        MINUTE,
        2 * MINUTE,
        4 * MINUTE,
        8 * MINUTE,
        15 * MINUTE,
        15 * MINUTE,
        15 * MINUTE,
    ]


def test_an_unreachable_reader_waits_longer_each_time(db: Session) -> None:
    reader = add_reader(db)
    other = add_reader(db, "reader_2")
    now = NOW
    delays = []
    for _ in range(6):
        delays.append(readers.mark_unreachable(db, "reader_1", now, "connection refused"))
        db.commit()
        db.refresh(reader)
        assert reader.next_try_at == now + delays[-1]
        assert reader.last_error == "connection refused"
        now += delays[-1]
    assert delays == [MINUTE, 2 * MINUTE, 4 * MINUTE, 8 * MINUTE, 15 * MINUTE, 15 * MINUTE]
    assert reader.failures == 6
    db.refresh(other)
    assert (other.failures, other.next_try_at) == (0, None)


def test_waiting_slots_lists_readers_with_a_future_retry_time(db: Session) -> None:
    add_reader(db)
    add_reader(db, "reader_2")
    assert readers.waiting_slots(db, NOW) == set()
    readers.mark_unreachable(db, "reader_1", NOW, "down")
    db.commit()
    assert readers.waiting_slots(db, NOW + MINUTE - timedelta(seconds=1)) == {"reader_1"}
    assert readers.waiting_slots(db, NOW + MINUTE) == set()


def test_all_waiting_means_every_enabled_reader_waits(db: Session) -> None:
    assert readers.all_waiting(db, NOW) is False  # nothing configured: nothing to wait for
    add_reader(db)
    add_reader(db, "reader_2", enabled=False)
    assert readers.all_waiting(db, NOW) is False
    readers.mark_unreachable(db, "reader_1", NOW, "down")
    db.commit()
    assert readers.all_waiting(db, NOW) is True  # the disabled one does not count
    assert readers.all_waiting(db, NOW + MINUTE) is False
    db.execute(update(AiReader).where(AiReader.slot == "reader_2").values(enabled=True))
    db.commit()
    assert readers.all_waiting(db, NOW) is False


def test_a_reachable_reader_is_forgiven(db: Session) -> None:
    reader = add_reader(db)
    for _ in range(3):
        readers.mark_unreachable(db, "reader_1", NOW, "down")
    readers.mark_reachable(db, "reader_1", NOW + MINUTE)
    db.commit()
    db.refresh(reader)
    assert (reader.failures, reader.next_try_at, reader.last_error) == (0, None, None)
    assert reader.last_seen_at == NOW + MINUTE
    assert readers.mark_unreachable(db, "reader_1", NOW, "down") == MINUTE


def test_a_reader_that_is_not_configured_does_not_break_the_job(db: Session) -> None:
    assert readers.mark_unreachable(db, "reader_2", NOW, "down") == MINUTE
    readers.mark_reachable(db, "reader_2", NOW)
    assert readers.waiting_slots(db, NOW) == set()


# --- loops -----------------------------------------------------------------------------------


@contextmanager
def running(settings: Settings, *loops: Callable[..., None]) -> Iterator[None]:
    stop = threading.Event()
    threads = [
        threading.Thread(target=loop, args=(settings,), kwargs={"stop": stop, "idle_sleep": 0.05})
        for loop in loops
    ]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        jobhelpers.ai_gate.set()
        stop.set()
        for thread in threads:
            thread.join(10)
        assert not any(t.is_alive() for t in threads)


def wait_for(what: str, condition: Callable[[], bool], timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)


@pytest.fixture(autouse=True)
def _reset_helpers() -> Iterator[None]:
    jobhelpers.ai_ran.clear()
    jobhelpers.echoed.clear()
    jobhelpers.ai_started.clear()
    jobhelpers.ai_gate.clear()
    yield
    jobhelpers.ai_gate.set()


def test_a_long_model_job_does_not_hold_up_the_other_jobs(settings: Settings, db: Session) -> None:
    blocked = add(db, "ai.test_block", {"n": 0}, priority=Priority.IMPORT)
    echoes = [add(db, "test.echo", {"n": n}, priority=Priority.PREVIEW) for n in (1, 2, 3)]
    with running(settings, worker.run_worker, worker.run_ai_worker):
        wait_for("the model job to start", jobhelpers.ai_started.is_set)
        wait_for("the other jobs", lambda: all(load(db, j).state == "done" for j in echoes))
        assert load(db, blocked).state == "running"
        assert jobhelpers.ai_ran == []
        jobhelpers.ai_gate.set()
        wait_for("the model job", lambda: load(db, blocked).state == "done")
    assert sorted(p["n"] for p in jobhelpers.echoed) == [1, 2, 3]
    assert jobhelpers.ai_ran == [{"n": 0}]


def test_the_main_loop_leaves_model_jobs_alone(settings: Settings, db: Session) -> None:
    ai = add(db, "ai.test_echo", priority=Priority.IMPORT)
    other = add(db, "test.echo", priority=Priority.MAINTENANCE)
    with running(settings, worker.run_worker):
        wait_for("the other job", lambda: load(db, other).state == "done")
        time.sleep(0.3)
    assert (load(db, ai).state, load(db, ai).attempts) == ("queued", 0)
    assert jobhelpers.ai_ran == []


def test_the_ai_loop_runs_model_jobs_only(settings: Settings, db: Session) -> None:
    ai = add(db, "ai.test_echo", priority=Priority.MAINTENANCE)
    other = add(db, "test.echo", priority=Priority.IMPORT)
    with running(settings, worker.run_ai_worker):
        wait_for("the model job", lambda: load(db, ai).state == "done")
        time.sleep(0.3)
    assert (load(db, other).state, load(db, other).attempts) == ("queued", 0)
    assert jobhelpers.echoed == []


def test_the_ai_loop_waits_for_an_unreachable_reader(settings: Settings, db: Session) -> None:
    add_reader(db)
    add_reader(db, "reader_2")
    readers.mark_unreachable(db, "reader_1", datetime.now(UTC), "down")
    db.commit()
    held = add(db, "ai.test_echo", {"reader": "reader_1"}, priority=Priority.IMPORT)
    free = add(db, "ai.test_echo", {"reader": "reader_2"})
    unassigned = add(db, "ai.test_echo", {})
    with running(settings, worker.run_ai_worker):
        wait_for(
            "the other jobs", lambda: all(load(db, j).state == "done" for j in (free, unassigned))
        )
        time.sleep(0.3)
        assert (load(db, held).state, load(db, held).attempts) == ("queued", 0)
        readers.mark_reachable(db, "reader_1", datetime.now(UTC))
        db.commit()
        wait_for("the held job", lambda: load(db, held).state == "done")


def test_the_ai_loop_does_not_look_for_jobs_while_every_reader_waits(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_reader(db)
    add_reader(db, "reader_2", enabled=False)
    readers.mark_unreachable(db, "reader_1", datetime.now(UTC), "down")
    db.commit()
    job_id = add(db, "ai.test_echo", {"reader": "reader_1"})
    real: Any = queue.claim
    calls: list[int] = []

    def spy(*args: Any, **kwargs: Any) -> queue.ClaimedJob | None:
        calls.append(1)
        return real(*args, **kwargs)  # type: ignore[no-any-return]

    monkeypatch.setattr(queue, "claim", spy)
    with running(settings, worker.run_ai_worker):
        time.sleep(0.5)
        assert calls == []
        readers.mark_reachable(db, "reader_1", datetime.now(UTC))
        db.commit()
        wait_for("the job", lambda: load(db, job_id).state == "done")
    assert calls


def test_the_ai_loop_survives_a_locked_database_when_finishing(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "FINISH_BACKOFF", (0.01, 0.01))
    job_id = add(db, "ai.test_echo")
    real: Any = queue.complete
    calls = 0

    def locked_twice(engine: Engine, ended: UUID, *args: object) -> bool:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise OperationalError("UPDATE job", {}, Exception("database is locked"))
        return bool(real(engine, ended, *args))

    monkeypatch.setattr(queue, "complete", locked_twice)
    with running(settings, worker.run_ai_worker):
        wait_for("the job", lambda: load(db, job_id).state == "done")
    assert calls == 3


def test_the_ai_loop_keeps_going_when_the_queue_is_unavailable(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = add(db, "ai.test_echo")
    real = queue.claim
    failed = threading.Event()

    def flaky(*args: Any, **kwargs: Any) -> queue.ClaimedJob | None:
        if not failed.is_set():
            failed.set()
            raise OperationalError("UPDATE job", {}, Exception("database is locked"))
        return real(*args, **kwargs)

    monkeypatch.setattr(queue, "claim", flaky)
    with running(settings, worker.run_ai_worker):
        wait_for("the job", lambda: load(db, job_id).state == "done")


def test_the_worker_process_runs_both_loops(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    ai_up = threading.Event()

    def main_loop(config: Settings, *, stop: threading.Event, watch_folders: bool) -> None:
        seen["main"], seen["watch"] = stop, watch_folders
        assert ai_up.wait(5)

    def ai_loop(config: Settings, *, stop: threading.Event) -> None:
        seen["ai"] = stop
        ai_up.set()
        seen["ai_stopped"] = stop.wait(5)

    monkeypatch.setattr(serve, "run_worker", main_loop)
    monkeypatch.setattr(serve, "run_ai_worker", ai_loop)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        serve._worker_main(settings.model_dump())
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert seen["ai"] is seen["main"]
    assert (seen["watch"], seen["ai_stopped"]) == (True, True)


@pytest.mark.parametrize("loop", [worker.run_worker, worker.run_ai_worker])
def test_a_loop_survives_an_error_outside_the_job(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch, loop: Callable[..., None]
) -> None:
    kind = "ai.test_echo" if loop is worker.run_ai_worker else "test.echo"
    first = add(db, kind, {"n": 1}, priority=Priority.IMPORT)
    second = add(db, kind, {"n": 2})
    real: Any = worker._run
    failed: list[UUID] = []

    def flaky(engine: Engine, name: str, job: queue.ClaimedJob) -> None:
        if not failed:
            failed.append(job.id)
            raise RuntimeError("not a job error")
        real(engine, name, job)

    monkeypatch.setattr(worker, "_run", flaky)
    with running(settings, loop):
        wait_for("the second job", lambda: load(db, second).state == "done")
    assert failed == [first]


def test_the_worker_process_ends_when_the_ai_loop_ends(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def main_loop(config: Settings, *, stop: threading.Event, watch_folders: bool) -> None:
        seen["stopped"] = stop.wait(5)

    def ai_loop(config: Settings, *, stop: threading.Event) -> None:
        raise RuntimeError("the AI loop broke")

    monkeypatch.setattr(serve, "run_worker", main_loop)
    monkeypatch.setattr(serve, "run_ai_worker", ai_loop)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        serve._worker_main(settings.model_dump())
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert seen["stopped"] is True
