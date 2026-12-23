import logging
import multiprocessing
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any

import uvicorn

from umseitig.app import create_app
from umseitig.config import Settings
from umseitig.db import migrate
from umseitig.jobs.worker import run_ai_worker, run_worker

log = logging.getLogger(__name__)

RESTART_PAUSE = 5.0
STOP_GRACE = 10.0


def uvicorn_kwargs(settings: Settings, host: str, port: int) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"host": host, "port": port, "proxy_headers": False}
    if settings.trusted_proxies:
        kwargs |= {"proxy_headers": True, "forwarded_allow_ips": ",".join(settings.trusted_proxies)}
    return kwargs


def _ai_main(config: Settings, stop: threading.Event) -> None:
    try:
        run_ai_worker(config, stop=stop)
    except Exception:
        log.exception("the AI loop failed")
    finally:
        # however it ended, the process ends too and the supervisor starts a new one
        stop.set()


def _worker_main(settings: dict[str, Any]) -> None:
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    config = Settings(**settings)
    # a daemon: a model call may run for minutes, and the lease frees its job when the process ends
    ai = threading.Thread(target=_ai_main, args=(config, stop), daemon=True)
    ai.start()
    try:
        run_worker(config, stop=stop, watch_folders=True)
    finally:
        stop.set()
        ai.join(STOP_GRACE)


def _reap_orphans(keep: int | None) -> None:
    """Reaps the dead children other than `keep`: as PID 1, the decode children a crashed worker
    left behind are ours, and nobody else waits for them. The worker is joined, not reaped here."""
    try:
        for task in Path(f"/proc/{os.getpid()}/task").iterdir():
            for pid in map(int, (task / "children").read_text().split()):
                if pid != keep:
                    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG)  # reaps it only if dead
    except OSError:
        pass  # gone meanwhile, or no /proc


def _supervise(settings: Settings, stopping: threading.Event) -> None:
    ctx = multiprocessing.get_context("spawn")
    process = None
    try:
        while not stopping.is_set():
            # not a daemon: the worker starts a child per image, and daemons may not have children
            process = ctx.Process(target=_worker_main, args=(settings.model_dump(),))
            process.start()
            while process.is_alive() and not stopping.is_set():
                process.join(0.5)
                if os.getpid() == 1:
                    _reap_orphans(process.pid)
            if not stopping.is_set():
                log.error("worker exited with code %s; restarting", process.exitcode)
                stopping.wait(RESTART_PAUSE)
    finally:
        if process is not None and process.is_alive():
            process.terminate()
            process.join(STOP_GRACE)
            if process.is_alive():
                process.kill()
                process.join()


def serve(
    settings: Settings,
    *,
    host: str = "0.0.0.0",  # noqa: S104
    port: int = 8080,
    with_worker: bool = True,
) -> None:
    if not os.access(settings.data_dir, os.W_OK):
        sys.exit(
            f"{settings.data_dir} is not writable for UID {os.getuid()}. "
            "With rootless Docker or Podman set UMSEITIG_UID=0 and UMSEITIG_GID=0 in .env."
        )
    # uploads are spooled here (TMPDIR in the image), not into a RAM-backed /tmp
    (settings.data_dir / "tmp").mkdir(exist_ok=True)
    migrate(settings.database_url)
    if warning := settings.plain_http_warning():
        log.warning(warning)
    if warning := settings.oidc_warning():
        log.warning(warning)
    if warning := settings.places_warning():
        log.warning(warning)
    # Uvicorn re-raises the signal it handled once it has shut down; the default SIGTERM action
    # would kill us before the worker is stopped, so turn it into a normal exit.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    stopping = threading.Event()
    supervisor = threading.Thread(target=_supervise, args=(settings, stopping))
    app = create_app(settings)  # before the worker starts: a failure here must leave no process
    if with_worker:
        supervisor.start()
    try:
        uvicorn.Server(uvicorn.Config(app, **uvicorn_kwargs(settings, host, port))).run()
    finally:
        stopping.set()
        if with_worker:
            supervisor.join()
        app.state.engine.dispose()
