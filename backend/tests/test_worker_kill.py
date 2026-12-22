import multiprocessing
import os
import signal
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from tests import jobhelpers
from tests.test_serve import children
from umseitig.config import Settings
from umseitig.jobs.queue import Priority, enqueue
from umseitig.models import Job

pytestmark = pytest.mark.slow

LEASE_SECONDS = 2


def kill_worker(pid: int) -> None:
    """SIGKILL a worker and its decode children, so no orphan outlives the test."""
    try:
        os.kill(pid, signal.SIGSTOP)  # frozen, it cannot start another child meanwhile
        kids = children(pid)
    except OSError:
        kids = []
    for kid in kids:
        with suppress(ProcessLookupError):
            os.kill(kid, signal.SIGKILL)
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def wait_for(what: str, condition: Callable[[], bool], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out after {timeout} s waiting for {what}"
        time.sleep(0.1)


@pytest.mark.usefixtures("engine")
def test_killed_worker_job_is_taken_over(settings: Settings, db: Session, tmp_path: Path) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()
    name = uuid.uuid4().hex
    job_id = enqueue(
        db,
        "test.marker",
        {"dir": str(marks), "name": name, "block": True},
        priority=Priority.IMPORT,
    )
    db.commit()

    ctx = multiprocessing.get_context("spawn")
    args = (settings.model_dump(), LEASE_SECONDS)
    workers = [ctx.Process(target=jobhelpers.run_worker_process, args=args) for _ in range(2)]
    try:
        workers[0].start()
        wait_for("worker A to start the job", (marks / f"{name}.started").exists, 60)
        assert workers[0].pid is not None
        os.kill(workers[0].pid, signal.SIGKILL)
        workers[0].join(10)

        workers[1].start()

        def finished() -> bool:
            assert workers[1].is_alive(), f"worker B exited with {workers[1].exitcode}"
            db.expire_all()
            job = db.get(Job, job_id)
            return job is not None and job.state == "done"

        wait_for("worker B to finish the job", finished, 45)
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.kill()
            if worker.pid is not None:
                worker.join(10)

    db.expire_all()
    job = db.get(Job, job_id)
    assert job is not None
    assert job.attempts == 2
    assert [p.name for p in marks.glob("*.done")] == [f"{name}.done"]
