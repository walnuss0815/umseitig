import multiprocessing
import os
import shutil
import signal
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests import jobhelpers
from tests.test_worker_kill import wait_for
from umseitig.config import Settings
from umseitig.models import SourceFile, User

pytestmark = pytest.mark.slow

LEASE_SECONDS = 2


@pytest.mark.usefixtures("engine")
@pytest.mark.timeout(300)  # 15-20 s: waits for lease expiry across killed workers
def test_killing_the_worker_never_loses_or_repeats_a_file(
    settings: Settings,
    db: Session,
    make_user: Callable[..., User],
    test_photos: dict[str, list[Path]],
    tmp_path: Path,
) -> None:
    make_user("editor", username="alice")
    settings.poll_seconds = 1
    settings.stable_seconds = 0
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    folder = settings.import_dir / "alice"
    sources = [*test_photos["front"], *test_photos["back"]]
    assert len(sources) == 6

    ctx = multiprocessing.get_context("spawn")
    args = (settings.model_dump(), str(hooks), LEASE_SECONDS)
    started: list[multiprocessing.process.BaseProcess] = []

    def start() -> multiprocessing.process.BaseProcess:
        worker = ctx.Process(target=jobhelpers.run_watching_worker_process, args=args)
        worker.start()
        started.append(worker)
        return worker

    def kill(worker: multiprocessing.process.BaseProcess) -> None:
        assert worker.pid is not None
        os.kill(worker.pid, signal.SIGKILL)
        worker.join(10)

    def count(*states: str) -> int:
        db.expire_all()
        return len(list(db.scalars(select(SourceFile).where(SourceFile.state.in_(states)))))

    try:
        worker = start()
        wait_for("the worker to start", lambda: folder.is_dir(), 60)
        for index, source in enumerate(sources):
            shutil.copy(source, folder / f"scan{index}{source.suffix}")
        wait_for("the first sighting", lambda: count("seen", "ready", "imported") > 0, 30)
        kill(worker)

        for stage in ("store", "before_delete", "after_delete"):
            (hooks / f"{stage}.arm").touch()
            worker = start()
            wait_for(f"the import to reach {stage}", (hooks / f"{stage}.fired").exists, 60)
            kill(worker)

        worker = start()

        def all_done() -> bool:
            assert worker.is_alive(), f"worker exited with {worker.exitcode}"
            return count("imported") == 6 and not list(folder.iterdir())

        wait_for("every file to be imported", all_done, 90)
    finally:
        for worker in started:
            if worker.is_alive():
                worker.kill()
            if worker.pid is not None:
                worker.join(10)

    db.expire_all()
    rows = list(db.scalars(select(SourceFile)))
    assert [r.state for r in rows] == ["imported"] * 6
    assert len({r.sha256 for r in rows}) == 6
    originals = [p for p in (settings.data_dir / "originals").rglob("*") if p.is_file()]
    assert len(originals) == 6
    assert not list(folder.iterdir())
    assert not list((settings.import_dir / "_error").glob("*"))
