import hashlib
import multiprocessing
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests import jobhelpers
from tests.exporthelpers import make_image, seed_photo
from tests.test_worker_kill import kill_worker, wait_for
from umseitig.config import Settings
from umseitig.export.runs import create_run
from umseitig.models import ExportItem, ExportRun, ExportTarget, User

pytestmark = pytest.mark.slow

LEASE_SECONDS = 2
PHOTOS = 12


@pytest.mark.usefixtures("engine")
@pytest.mark.timeout(900)  # about a minute, but the waits are generous for a machine under load
def test_killing_the_worker_mid_export_never_overwrites_or_doubles(
    settings: Settings,
    db: Session,
    make_user: Callable[..., User],
    tmp_path: Path,
) -> None:
    settings.export_dir = tmp_path / "export"
    settings.export_dir.mkdir()
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    user = make_user("editor")
    target = ExportTarget(
        name="Disk", type="folder", settings={"subfolder": "k", "parallel_exports": 4}
    )
    db.add(target)
    photos = [
        seed_photo(
            db, settings, make_image(tmp_path / f"p{i}.jpg", (40 + i, 30)), rotation=90 * (i % 2)
        )
        for i in range(PHOTOS)
    ]
    run = create_run(db, user, target, photos, album_id=None, send_anyway=False)
    db.commit()
    run_id = run.id

    ctx = multiprocessing.get_context("spawn")
    args = (settings.model_dump(), str(hooks), LEASE_SECONDS)
    started: list[multiprocessing.process.BaseProcess] = []

    def start() -> multiprocessing.process.BaseProcess:
        worker = ctx.Process(target=jobhelpers.run_exporting_worker_process, args=args)
        worker.start()
        started.append(worker)
        return worker

    def kill(worker: multiprocessing.process.BaseProcess) -> None:
        assert worker.pid is not None
        kill_worker(worker.pid)
        worker.join(10)

    try:
        for stage in ("before_link", "after_link"):
            (hooks / f"{stage}.arm").touch()
            worker = start()
            wait_for(f"the export to reach {stage}", (hooks / f"{stage}.fired").exists, 180)
            kill(worker)

        worker = start()

        def finished() -> bool:
            assert worker.is_alive(), f"worker exited with {worker.exitcode}"
            db.expire_all()
            return db.get_one(ExportRun, run_id).state == "done"

        wait_for("the export to finish", finished, 180)
    finally:
        for worker in started:
            if worker.pid is not None:
                if worker.is_alive():
                    kill_worker(worker.pid)
                worker.join(10)

    db.expire_all()
    rows = list(db.scalars(select(ExportItem).where(ExportItem.run_id == run_id)))
    assert len(rows) == PHOTOS
    assert {r.state for r in rows} <= {"done", "already_there"}
    files = sorted(
        p for p in settings.export_dir.rglob("*") if p.is_file() and not p.name.startswith(".")
    )
    assert [p.relative_to(settings.export_dir).as_posix() for p in files] == sorted(
        r.remote_id or "" for r in rows
    )
    for row in rows:
        written = settings.export_dir / (row.remote_id or "")
        assert hashlib.sha256(written.read_bytes()).hexdigest() == row.file_sha256
