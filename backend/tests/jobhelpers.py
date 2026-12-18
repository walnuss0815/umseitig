import os
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from umseitig.config import Settings
from umseitig.jobs import queue
from umseitig.jobs.registry import register
from umseitig.jobs.worker import run_worker

echoed: list[dict[str, Any]] = []


@register("test.echo")
def echo(payload: dict[str, Any]) -> None:
    echoed.append(payload)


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
