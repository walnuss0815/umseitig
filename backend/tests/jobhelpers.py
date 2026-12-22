import os
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.export.targets.folder import FolderTarget
from umseitig.imports import importer, watcher
from umseitig.jobs import queue
from umseitig.jobs.registry import register
from umseitig.jobs.worker import run_worker
from umseitig.models import Job
from umseitig.storage.originals import store_original


def queued(db: Session, type: str) -> list[dict[str, Any]]:
    """Payloads of the queued jobs of a type, oldest first."""
    db.expire_all()
    jobs = select(Job.payload).where(Job.type == type, Job.state == "queued")
    return list(db.scalars(jobs.order_by(Job.created_at, Job.id)))


echoed: list[dict[str, Any]] = []


@register("test.echo")
def echo(payload: dict[str, Any]) -> None:
    echoed.append(payload)


ai_ran: list[dict[str, Any]] = []
ai_started = threading.Event()
ai_gate = threading.Event()


@register("ai.test_echo")
def ai_echo(payload: dict[str, Any]) -> None:
    ai_ran.append(payload)


@register("ai.test_block")
def ai_block(payload: dict[str, Any]) -> None:
    ai_started.set()
    ai_gate.wait(30)
    ai_ran.append(payload)


def _create_exclusive(path: Path) -> bool:
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return False
    return True


@register("test.marker")
def marker(payload: dict[str, Any]) -> None:
    base = Path(payload["dir"]) / payload["name"]
    if base.with_suffix(".done").exists():
        return
    first = _create_exclusive(base.with_suffix(".first"))
    base.with_suffix(".started").touch()
    if payload.get("block") and first:
        time.sleep(3600)
    _create_exclusive(base.with_suffix(".done"))


def die_child(*_: Any) -> None:
    os._exit(3)


def run_worker_process(settings: dict[str, Any], lease_seconds: float | None = None) -> None:
    if lease_seconds is not None:
        queue.LEASE = timedelta(seconds=lease_seconds)
    run_worker(Settings(**settings), idle_sleep=0.2)


def run_watching_worker_process(
    settings: dict[str, Any], hooks_dir: str, lease_seconds: float
) -> None:
    """A worker with the folder watcher whose import can be made to hang once, on demand.

    Creating `<hooks_dir>/<stage>.arm` makes the next import reaching that stage rename it to
    `<stage>.fired` and sleep, so a test can kill the process at exactly that point.
    """
    queue.LEASE = timedelta(seconds=lease_seconds)
    queue.MAX_ATTEMPTS = 10  # every kill costs the running job one attempt
    watcher.LOCK_TTL = timedelta(seconds=lease_seconds)
    hooks = Path(hooks_dir)
    config = Settings(**settings)
    # the import job reads its settings from the environment
    os.environ.update(
        UMSEITIG_SECRET_KEY=config.secret_key.get_secret_value(),
        UMSEITIG_DATA_DIR=str(config.data_dir),
        UMSEITIG_IMPORT_DIR=str(config.import_dir),
        UMSEITIG_DATABASE_URL=config.database_url,
    )

    def hang(stage: str) -> None:
        try:
            (hooks / f"{stage}.arm").rename(hooks / f"{stage}.fired")
        except FileNotFoundError:
            return
        time.sleep(3600)

    real_unlink = Path.unlink

    def store(*args: Any, **kwargs: Any) -> Any:
        hang("store")
        return store_original(*args, **kwargs)

    def unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        watched = config.import_dir in self.parents
        if watched:
            hang("before_delete")
        real_unlink(self, *args, **kwargs)
        if watched:
            hang("after_delete")

    importer.store_original = store  # type: ignore[attr-defined]
    Path.unlink = unlink  # type: ignore[method-assign]
    run_worker(config, idle_sleep=0.2, watch_folders=True)


def run_exporting_worker_process(
    settings: dict[str, Any], hooks_dir: str, lease_seconds: float
) -> None:
    """A worker whose folder export can be made to hang once, right before or after a file is
    linked into place.

    Creating `<hooks_dir>/<stage>.arm` makes the next export reaching that stage rename it to
    `<stage>.fired` and sleep, so a test can kill the process at exactly that point.
    """
    queue.LEASE = timedelta(seconds=lease_seconds)
    queue.MAX_ATTEMPTS = 10  # every kill costs the running job one attempt
    hooks = Path(hooks_dir)
    config = Settings(**settings)
    # the export job reads its settings from the environment
    os.environ.update(
        UMSEITIG_SECRET_KEY=config.secret_key.get_secret_value(),
        UMSEITIG_DATA_DIR=str(config.data_dir),
        UMSEITIG_EXPORT_DIR=str(config.export_dir),
        UMSEITIG_DATABASE_URL=config.database_url,
    )

    def hang(stage: str) -> None:
        try:
            (hooks / f"{stage}.arm").rename(hooks / f"{stage}.fired")
        except FileNotFoundError:
            return
        time.sleep(3600)

    real_link = FolderTarget._link

    def link(self: FolderTarget, tmp: Path, final: Path) -> None:
        hang("before_link")
        real_link(self, tmp, final)
        hang("after_link")

    FolderTarget._link = link  # type: ignore[method-assign]
    run_worker(config, idle_sleep=0.2)
