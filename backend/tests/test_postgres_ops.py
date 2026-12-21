import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect, text

from umseitig.config import Settings
from umseitig.db import check_migrations, migrate
from umseitig.jobs import heartbeat

LOCK_ID = 7355609


@pytest.fixture
def postgres(engine: Engine) -> Engine:
    if engine.dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL")
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    return engine


def handles_sigterm(pid: int) -> bool:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("SigCgt:"):
            return bool(int(line.split()[1], 16) & (1 << (signal.SIGTERM - 1)))
    return False


def wait_for(what: str, condition: Callable[[], bool], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out after {timeout} s waiting for {what}"
        time.sleep(0.1)


def test_migrate_waits_for_the_advisory_lock(postgres: Engine, settings: Settings) -> None:
    done = threading.Event()

    def run() -> None:
        migrate(settings.database_url)
        done.set()

    with postgres.connect() as holder:
        holder.execute(text(f"SELECT pg_advisory_lock({LOCK_ID})"))
        thread = threading.Thread(target=run)
        thread.start()
        assert not done.wait(2), "migrate did not wait for the lock"
        assert not inspect(postgres).has_table("job")
        holder.execute(text(f"SELECT pg_advisory_unlock({LOCK_ID})"))
        holder.commit()
    thread.join(60)
    assert done.is_set()
    assert check_migrations(postgres)


def test_concurrent_migrations_both_succeed(postgres: Engine, settings: Settings) -> None:
    # processes, as with pods: Alembic's context proxy is global to a process
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("UMSEITIG_")},
        "UMSEITIG_SECRET_KEY": "t" * 32,
        "UMSEITIG_DATABASE_URL": settings.database_url,
        "UMSEITIG_DATA_DIR": str(settings.data_dir),
    }
    exe = str(Path(sys.executable).parent / "umseitig")
    procs = [subprocess.Popen([exe, "migrate"], env=env) for _ in range(4)]  # noqa: S603
    try:
        assert [p.wait(180) for p in procs] == [0, 0, 0, 0]
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait(10)
    assert check_migrations(postgres)


@pytest.mark.slow
def test_worker_process_waits_for_head_and_stops_on_sigterm(
    postgres: Engine, settings: Settings, tmp_path: Path
) -> None:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("UMSEITIG_")},
        "UMSEITIG_SECRET_KEY": "t" * 32,
        "UMSEITIG_DATABASE_URL": settings.database_url,
        "UMSEITIG_DATA_DIR": str(settings.data_dir),
        "UMSEITIG_IMPORT_DIR": str(settings.import_dir),
    }
    exe = Path(sys.executable).parent / "umseitig"
    worker = subprocess.Popen([str(exe), "worker"], env=env)  # noqa: S603
    try:
        time.sleep(3)
        assert worker.poll() is None
        assert not inspect(postgres).has_table("job"), "the worker touched an unmigrated database"
        migrate(settings.database_url)
        wait_for("heartbeat", lambda: bool(heartbeat.ages(postgres, datetime.now(UTC))), 30)
        worker.send_signal(signal.SIGTERM)
        assert worker.wait(30) == 0
        assert heartbeat.ages(postgres, datetime.now(UTC)) == {}
        with postgres.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM worker_lock")).scalar_one() == 0
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(10)


@pytest.mark.slow
def test_worker_process_stops_on_sigterm_while_waiting(
    postgres: Engine, settings: Settings
) -> None:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("UMSEITIG_")},
        "UMSEITIG_SECRET_KEY": "t" * 32,
        "UMSEITIG_DATABASE_URL": settings.database_url,
        "UMSEITIG_DATA_DIR": str(settings.data_dir),
    }
    worker = subprocess.Popen([str(Path(sys.executable).parent / "umseitig"), "worker"], env=env)  # noqa: S603
    try:
        # a slow start (many imports, a busy machine) must not let the signal in before the
        # worker handles it: SigCgt lists the signals with a handler
        wait_for("its SIGTERM handler", lambda: handles_sigterm(worker.pid), 60)
        time.sleep(1)  # now it waits for the schema
        assert worker.poll() is None
        worker.send_signal(signal.SIGTERM)
        assert worker.wait(15) == 0
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(10)
