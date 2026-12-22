import os
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from umseitig.config import Settings
from umseitig.jobs import worker


def old_file(path: Path, age: timedelta) -> Path:
    path.write_bytes(b"x")
    stamp = time.time() - age.total_seconds()
    os.utime(path, (stamp, stamp))
    return path


def run_until(settings: Settings, done: Callable[[], bool]) -> None:
    stop = threading.Event()
    thread = threading.Thread(
        target=worker.run_worker, args=(settings,), kwargs={"stop": stop, "idle_sleep": 0.05}
    )
    thread.start()
    deadline = time.monotonic() + 20
    while not done() and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    thread.join(10)


def tmp_dir(settings: Settings) -> Path:
    path = settings.data_dir / "tmp"
    path.mkdir(exist_ok=True)
    return path


def test_worker_start_removes_stale_tmp_files_only(settings: Settings, engine: Engine) -> None:
    stale = old_file(tmp_dir(settings) / "stale", timedelta(hours=2))
    fresh = old_file(tmp_dir(settings) / "fresh", timedelta(minutes=5))
    run_until(settings, lambda: not stale.exists())
    assert not stale.exists()
    assert fresh.exists()


def test_running_worker_removes_stale_tmp_files_hourly(
    settings: Settings, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "PURGE_EVERY", timedelta(seconds=0.1))
    late = tmp_dir(settings) / "late"
    stop = threading.Event()
    thread = threading.Thread(
        target=worker.run_worker, args=(settings,), kwargs={"stop": stop, "idle_sleep": 0.05}
    )
    thread.start()
    time.sleep(0.5)  # the sweep at its start found nothing
    old_file(late, timedelta(hours=2))
    deadline = time.monotonic() + 20
    while late.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    thread.join(10)
    assert not late.exists()

