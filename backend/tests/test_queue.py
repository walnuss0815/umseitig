import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests import jobhelpers
from tests.suggesthelpers import make_photo
from umseitig.config import Settings
from umseitig.jobs import queue, registry, worker
from umseitig.jobs.locks import acquire_lock, release_lock
from umseitig.jobs.queue import (
    BACKOFF,
    KEEP_FINISHED,
    LEASE,
    MAX_ATTEMPTS,
    Priority,
    claim,
    complete,
    enqueue,
    fail,
    purge_finished,
    retry_later,
)
from umseitig.jobs.worker import run_worker
from umseitig.models import Job

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def add(
    db: Session,
    priority: int = Priority.IMPORT,
    *,
    dedupe_key: str | None = None,
    run_after: datetime = NOW,
) -> UUID:
    job_id = enqueue(
        db, "test.echo", {}, priority=priority, dedupe_key=dedupe_key, run_after=run_after
    )
    db.commit()
    return job_id


def load(db: Session, job_id: UUID) -> Job:
    db.expire_all()
    job = db.get(Job, job_id)
    assert job is not None
    return job


def test_claim_order(db: Session, engine: Engine) -> None:
    export = add(db, Priority.EXPORT)
    imp = add(db, Priority.IMPORT)
    preview = add(db, Priority.PREVIEW)
    add(db, Priority.IMPORT, run_after=NOW + MINUTE)
    claimed = [claim(engine, "w", NOW) for _ in range(4)]
    assert [c.id for c in claimed if c] == [preview, imp, export]
    assert claimed[3] is None


def test_dedupe_returns_existing_id(db: Session) -> None:
    first = add(db, dedupe_key="same")
    assert add(db, dedupe_key="same") == first
    assert add(db, dedupe_key="other") != first


def test_a_lost_enqueue_race_returns_the_winner_and_keeps_the_callers_work(
    db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with Session(engine) as other:
        winner = add(other, dedupe_key="race")
    mine = add(db, dedupe_key="mine")  # work of the caller's transaction that must survive
    db.add(Job(type="test.echo", payload={}, priority=Priority.IMPORT, dedupe_key="late"))
    original: Any = db.scalar
    seen: list[int] = []

    def blind_once(*args: Any, **kwargs: Any) -> Any:
        seen.append(1)
        return None if len(seen) == 1 else original(*args, **kwargs)

    monkeypatch.setattr(db, "scalar", blind_once)

    assert enqueue(db, "test.echo", {}, priority=Priority.IMPORT, dedupe_key="race") == winner
    db.commit()

    keys = set(db.scalars(select(Job.dedupe_key)))
    assert keys == {"race", "mine", "late"}
    assert load(db, mine).dedupe_key == "mine"


def test_fail_backoff_and_final_state(db: Session, engine: Engine) -> None:
    job_id = add(db, run_after=NOW)
    now = NOW
    for delay in BACKOFF:
        job = claim(engine, "w", now)
        assert job is not None
        assert fail(engine, job_id, "w", "boom", now)
        row = load(db, job_id)
        assert (row.state, row.run_after, row.error) == ("queued", now + delay, "boom")
        assert claim(engine, "w", now + delay - timedelta(seconds=1)) is None
        now += delay
    assert claim(engine, "w", now) is not None
    assert fail(engine, job_id, "w", "boom", now)
    row = load(db, job_id)
    assert (row.state, row.attempts) == ("failed", MAX_ATTEMPTS)
    assert claim(engine, "w", now + timedelta(days=1)) is None


def test_retry_later_does_not_use_attempt(db: Session, engine: Engine) -> None:
    job_id = add(db, run_after=NOW)
    job = claim(engine, "w", NOW)
    assert job is not None
    assert job.attempts == 1
    assert retry_later(engine, job_id, "w", 5 * MINUTE, NOW)
    row = load(db, job_id)
    assert (row.state, row.attempts, row.run_after) == ("queued", 0, NOW + 5 * MINUTE)


def test_expired_lease_taken_over(db: Session, engine: Engine) -> None:
    add(db, run_after=NOW)
    assert claim(engine, "A", NOW) is not None
    assert claim(engine, "B", NOW + LEASE - timedelta(seconds=1)) is None
    taken = claim(engine, "B", NOW + timedelta(seconds=61))
    assert taken is not None
    assert taken.attempts == 2


def test_stale_worker_cannot_complete(db: Session, engine: Engine) -> None:
    job_id = add(db, run_after=NOW)
    assert claim(engine, "A", NOW) is not None
    assert claim(engine, "B", NOW + timedelta(seconds=61)) is not None
    assert not complete(engine, job_id, "A")
    row = load(db, job_id)
    assert (row.state, row.worker) == ("running", "B")
    assert complete(engine, job_id, "B")
    assert load(db, job_id).state == "done"


def test_poison_job_stops_after_max_attempts(db: Session, engine: Engine) -> None:
    job_id = add(db, run_after=NOW)
    now = NOW
    for attempt in range(1, MAX_ATTEMPTS + 1):
        job = claim(engine, f"w{attempt}", now)
        assert job is not None
        assert job.attempts == attempt
        now += timedelta(seconds=61)
    assert claim(engine, "w5", now) is None
    row = load(db, job_id)
    assert (row.state, row.error, row.attempts) == ("failed", "lease expired", MAX_ATTEMPTS)


def test_purge_finished(db: Session, engine: Engine) -> None:
    old_done, old_failed, recent, queued = (add(db, run_after=NOW) for _ in range(4))
    for job_id, state, age in [
        (old_done, "done", KEEP_FINISHED + MINUTE),
        (old_failed, "failed", KEEP_FINISHED + MINUTE),
        (recent, "done", KEEP_FINISHED - MINUTE),
        (queued, "queued", KEEP_FINISHED * 2),
    ]:
        row = load(db, job_id)
        row.state = state
        row.updated_at = NOW - age
        db.commit()
    assert purge_finished(engine, NOW) == 2
    assert {j.id for j in db.query(Job)} == {recent, queued}


def test_purge_keeps_failed_jobs_that_block_a_new_queueing(
    db: Session, engine: Engine, settings: Settings
) -> None:
    front = make_photo(db, settings).front
    version = front.edit_version
    kinds = {
        add(db, dedupe_key=f"analysis:{front.id}:{version}"): "analysis.front",
        add(db, dedupe_key=f"orientation:{front.id}:{version}:rev"): "orientation.detect",
        add(db): "test.echo",
    }
    for job_id, type_ in kinds.items():
        row = load(db, job_id)
        row.type, row.state = type_, "failed"
        row.updated_at = NOW - KEEP_FINISHED - MINUTE
        db.commit()
    assert purge_finished(engine, NOW) == 1
    assert {j.type for j in db.query(Job)} == {"analysis.front", "orientation.detect"}


def test_purge_drops_kept_failed_jobs_of_gone_sides_and_old_edits(
    db: Session, engine: Engine, settings: Settings
) -> None:
    front = make_photo(db, settings).front
    kinds = {
        f"analysis:{front.id}:{front.edit_version}": True,
        f"orientation:{front.id}:{front.edit_version}:rev": True,
        f"analysis:{uuid.uuid4()}:0": False,  # the side is gone
        f"orientation:{front.id}:{front.edit_version + 1}:rev": False,  # an edit made it stale
    }
    for key in kinds:
        job_id = add(db, dedupe_key=key)
        row = load(db, job_id)
        row.type = "analysis.front" if key.startswith("analysis") else "orientation.detect"
        row.state = "failed"
        row.updated_at = NOW - KEEP_FINISHED - MINUTE
        db.commit()
    assert purge_finished(engine, NOW) == 2
    assert {j.dedupe_key for j in db.query(Job)} == {k for k, keep in kinds.items() if keep}


def add_failed(db: Session, key: str | None, type_: str = "analysis.front") -> None:
    row = load(db, add(db, dedupe_key=key))
    row.type, row.state = type_, "failed"
    row.updated_at = NOW - KEEP_FINISHED - MINUTE
    db.commit()


def test_purge_drops_kept_failed_jobs_with_an_unparsable_key(
    db: Session, engine: Engine, settings: Settings
) -> None:
    front = make_photo(db, settings).front
    live = f"analysis:{front.id}:{front.edit_version}"
    for key in (live, None, "analysis", "analysis:not-a-uuid:0", f"analysis:{front.id}:x"):
        add_failed(db, key)
    assert purge_finished(engine, NOW) == 4
    assert [j.dedupe_key for j in db.query(Job)] == [live]


def test_purge_looks_at_the_kept_failed_jobs_in_chunks(
    db: Session, engine: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue, "CHUNK", 2)
    live = [
        f"analysis:{front.id}:{front.edit_version}"
        for front in (make_photo(db, settings).front for _ in range(3))
    ]
    gone = [f"analysis:{uuid.uuid4()}:0" for _ in range(5)]
    for key in (*live, *gone):
        add_failed(db, key)
    assert purge_finished(engine, NOW) == 5
    assert {j.dedupe_key for j in db.query(Job)} == set(live)


def test_lock_exclusive_and_takeover(engine: Engine) -> None:
    ttl = 30 * timedelta(seconds=1)
    assert acquire_lock(engine, "scan", "A", ttl, NOW)
    assert acquire_lock(engine, "scan", "A", ttl, NOW + timedelta(seconds=10))
    assert not acquire_lock(engine, "scan", "B", ttl, NOW + timedelta(seconds=20))
    assert acquire_lock(engine, "scan", "B", ttl, NOW + timedelta(seconds=41))
    assert not acquire_lock(engine, "scan", "A", ttl, NOW + timedelta(seconds=42))
    release_lock(engine, "scan", "A")
    assert not acquire_lock(engine, "scan", "A", ttl, NOW + timedelta(seconds=43))
    release_lock(engine, "scan", "B")
    assert acquire_lock(engine, "scan", "A", ttl, NOW + timedelta(seconds=43))


def run_until(settings: Settings, done: Callable[[], bool]) -> None:
    stop = threading.Event()
    thread = threading.Thread(
        target=run_worker, args=(settings,), kwargs={"stop": stop, "idle_sleep": 0.05}
    )
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not done() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert done(), "worker did not finish the job within 15 s"
    finally:
        stop.set()
        thread.join(10)
        assert not thread.is_alive()


def test_run_worker_completes_job(settings: Settings, db: Session) -> None:
    jobhelpers.echoed.clear()
    job_id = enqueue(db, "test.echo", {"n": 1}, priority=Priority.IMPORT)
    db.commit()
    run_until(settings, lambda: load(db, job_id).state == "done")
    assert jobhelpers.echoed == [{"n": 1}]


def test_unknown_type_fails(settings: Settings, db: Session) -> None:
    job_id = enqueue(db, "no.such.type", {}, priority=Priority.IMPORT)
    db.commit()
    run_until(settings, lambda: load(db, job_id).error == "unknown job type")
    row = load(db, job_id)
    assert (row.state, row.attempts) == ("queued", 1)


def test_handler_retry_later_and_error(settings: Settings, db: Session) -> None:
    retried = threading.Event()

    @registry.register("test.retry")
    def _retry(_: dict[str, object]) -> None:
        retried.set()
        raise queue.RetryLater(timedelta(hours=1))

    @registry.register("test.error")
    def _error(_: dict[str, object]) -> None:
        raise ValueError("bad input")

    retry = enqueue(db, "test.retry", {}, priority=Priority.IMPORT)
    error = enqueue(db, "test.error", {}, priority=Priority.PREVIEW)
    db.commit()
    run_until(
        settings,
        lambda: (
            load(db, error).error == "ValueError: bad input"
            # a job that was never claimed is also queued with 0 attempts
            and retried.is_set()
            and load(db, retry).state == "queued"
            and load(db, retry).attempts == 0
        ),
    )
    assert load(db, error).state == "queued"


@pytest.mark.parametrize("finish", ["complete", "fail"])
def test_a_locked_database_when_finishing_does_not_end_the_worker(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch, finish: str
) -> None:
    monkeypatch.setattr(worker, "FINISH_BACKOFF", (0.01, 0.01))
    real = getattr(queue, finish)
    job_type = "test.echo" if finish == "complete" else "no.such.type"
    job_id = enqueue(db, job_type, {"n": 2}, priority=Priority.IMPORT)
    db.commit()
    calls = 0

    def locked_twice(engine: Engine, ended: UUID, *args: object) -> object:
        nonlocal calls
        if ended == job_id:
            calls += 1
            if calls <= 2:
                raise OperationalError("UPDATE job", {}, Exception("database is locked"))
        return real(engine, ended, *args)

    monkeypatch.setattr(queue, finish, locked_twice)
    if finish == "complete":
        run_until(settings, lambda: load(db, job_id).state == "done")
    else:
        run_until(settings, lambda: load(db, job_id).error == "unknown job type")
    assert calls == 3


def test_heartbeat_stops_when_handler_raises_system_exit(
    settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue, "HEARTBEAT_SECONDS", 0.05)
    started = threading.Event()

    @registry.register("test.exit")
    def _exit(_: dict[str, object]) -> None:
        started.set()
        time.sleep(0.3)
        raise SystemExit(1)

    job_id = enqueue(db, "test.exit", {}, priority=Priority.IMPORT)
    db.commit()
    raised: list[BaseException] = []

    def target() -> None:
        try:
            run_worker(settings, idle_sleep=0.05)
        except BaseException as error:  # noqa: BLE001
            raised.append(error)

    before = set(threading.enumerate())
    worker = threading.Thread(target=target)
    worker.start()
    worker.join(15)
    assert not worker.is_alive()
    assert started.is_set()
    assert [type(e) for e in raised] == [SystemExit]
    assert set(threading.enumerate()) <= before
    lease = load(db, job_id).lease_until
    time.sleep(0.5)
    assert load(db, job_id).lease_until == lease
