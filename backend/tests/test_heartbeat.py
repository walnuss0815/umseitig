import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.jobs import heartbeat
from umseitig.jobs.worker import run_worker
from umseitig.models import WorkerLock


def now() -> datetime:
    return datetime.now(UTC)


def test_beat_writes_and_refreshes_a_row(engine: Engine) -> None:
    start = now()
    heartbeat.beat(engine, "host:1", start)
    assert heartbeat.ages(engine, start) == {"heartbeat:host:1": pytest.approx(0)}
    later = start + timedelta(seconds=15)
    heartbeat.beat(engine, "host:1", later)
    assert heartbeat.ages(engine, later) == {"heartbeat:host:1": pytest.approx(0)}


def test_heartbeat_goes_stale_after_two_minutes(engine: Engine) -> None:
    start = now()
    heartbeat.beat(engine, "host:1", start)
    assert heartbeat.host_is_alive(engine, start + timedelta(seconds=119), "host")
    assert not heartbeat.host_is_alive(engine, start + timedelta(seconds=121), "host")


def test_host_check_ignores_other_hosts(engine: Engine) -> None:
    heartbeat.beat(engine, "other:1", now())
    assert not heartbeat.host_is_alive(engine, now(), "host")
    # "_" is a LIKE wildcard: it must not match another host name
    heartbeat.beat(engine, "ho_t:1", now())
    assert not heartbeat.host_is_alive(engine, now(), "host")
    assert heartbeat.host_is_alive(engine, now(), "ho_t")


def test_old_stale_rows_are_forgotten(engine: Engine, db: Session) -> None:
    start = now()
    heartbeat.beat(engine, "gone:1", start)
    heartbeat.beat(engine, "host:1", start + timedelta(days=2))
    heartbeat.forget_old(engine, start + timedelta(days=2))
    assert list(db.scalars(select(WorkerLock.name))) == ["heartbeat:host:1"]


def test_worker_writes_a_heartbeat_and_removes_it_on_exit(
    settings: Settings, engine: Engine
) -> None:
    stop = threading.Event()
    seen: list[dict[str, float]] = []

    def watch() -> None:
        deadline = time.monotonic() + 20
        while not seen and time.monotonic() < deadline:
            if ages := heartbeat.ages(engine, now()):
                seen.append(ages)
            time.sleep(0.05)
        stop.set()

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    run_worker(settings, stop=stop, idle_sleep=0.05, name="w:1")
    thread.join(5)
    assert seen
    assert list(seen[0]) == ["heartbeat:w:1"]
    assert heartbeat.ages(engine, now()) == {}


def test_worker_warns_when_the_place_database_is_missing(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    settings = settings.model_copy(update={"places_db": settings.data_dir / "places.sqlite"})
    stop = threading.Event()
    stop.set()
    with caplog.at_level("WARNING", logger="umseitig.jobs.worker"):
        run_worker(settings, stop=stop, idle_sleep=0.05, name="w:1")
    assert "UMSEITIG_PLACES_DB" in caplog.text
    assert str(settings.places_db) in caplog.text


def test_old_rows_are_cleaned_hourly_not_on_every_beat(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    cleanups: list[datetime] = []
    monkeypatch.setattr(heartbeat, "INTERVAL", 0.01)
    monkeypatch.setattr(heartbeat, "forget_old", lambda _engine, at: cleanups.append(at))
    done = threading.Event()
    thread = threading.Thread(target=heartbeat.run, args=(engine, "w:1", done))
    thread.start()
    time.sleep(0.5)
    done.set()
    thread.join(5)
    assert len(cleanups) == 1
