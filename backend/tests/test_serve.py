import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest

from umseitig.config import Settings
from umseitig.serve import serve, uvicorn_kwargs


def test_serve_stops_with_clear_message_when_data_dir_not_writable(settings: Settings) -> None:
    settings.data_dir.chmod(0o555)
    try:
        with pytest.raises(SystemExit, match=f"{settings.data_dir} is not writable"):
            serve(settings, with_worker=False)
    finally:
        settings.data_dir.chmod(0o755)


def test_uvicorn_kwargs_without_trusted_proxies(settings: Settings) -> None:
    kwargs = uvicorn_kwargs(settings, "0.0.0.0", 1234)  # noqa: S104
    assert kwargs["proxy_headers"] is False
    assert (kwargs["host"], kwargs["port"]) == ("0.0.0.0", 1234)  # noqa: S104


def test_uvicorn_kwargs_with_trusted_proxies(settings: Settings) -> None:
    settings = settings.model_copy(update={"trusted_proxies": ["10.0.0.1", "10.0.0.2"]})
    kwargs = uvicorn_kwargs(settings, "127.0.0.1", 1234)
    assert kwargs["proxy_headers"] is True
    assert kwargs["forwarded_allow_ips"] == "10.0.0.1,10.0.0.2"


def wait_for(what: str, condition: Callable[[], bool], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out after {timeout} s waiting for {what}"
        time.sleep(0.1)


def children(pid: int) -> list[int]:
    found: list[int] = []
    for task in Path(f"/proc/{pid}/task").iterdir():
        found += [int(c) for c in (task / "children").read_text().split()]
    return found


def spawned_workers(pid: int) -> list[int]:
    workers = []
    for child in children(pid):
        try:
            cmdline = Path(f"/proc/{child}/cmdline").read_bytes().decode(errors="replace")
        except OSError:
            continue
        if "multiprocessing.spawn" in cmdline:
            workers.append(child)
    return workers


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=2) as r:  # noqa: S310
            return bool(r.status == 200)
    except OSError:
        return False


@pytest.mark.slow
def test_serve_restarts_worker_and_stops_cleanly(tmp_path: Path) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("UMSEITIG_")},
        "UMSEITIG_SECRET_KEY": "t" * 32,
        "UMSEITIG_DATA_DIR": str(tmp_path),
    }
    exe = Path(sys.executable).parent / "umseitig"
    serve = subprocess.Popen(  # noqa: S603
        [str(exe), "serve", "--host", "127.0.0.1", "--port", str(port)], env=env
    )
    pids: set[int] = set()
    try:
        wait_for("/health/ready", lambda: ready(port), 20)
        wait_for("worker process", lambda: bool(spawned_workers(serve.pid)), 10)
        worker = spawned_workers(serve.pid)[0]
        pids.add(worker)
        os.kill(worker, signal.SIGKILL)

        def replaced() -> bool:
            assert serve.poll() is None, "serve exited"
            return any(p != worker for p in spawned_workers(serve.pid))

        wait_for("replacement worker", replaced, 10)
        new_worker = next(p for p in spawned_workers(serve.pid) if p != worker)
        pids.add(new_worker)

        serve.send_signal(signal.SIGTERM)
        serve.wait(15)
        assert not alive(new_worker)
    finally:
        if serve.poll() is None:
            serve.kill()
            serve.wait(10)
        for pid in pids:
            if alive(pid):
                os.kill(pid, signal.SIGKILL)
