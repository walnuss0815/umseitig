import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest

from umseitig.config import Settings
from umseitig.serve import _reap_orphans, serve, uvicorn_kwargs


def test_serve_stops_with_clear_message_when_data_dir_not_writable(settings: Settings) -> None:
    settings.data_dir.chmod(0o555)
    try:
        with pytest.raises(SystemExit, match=f"{settings.data_dir} is not writable"):
            serve(settings, with_worker=False)
    finally:
        settings.data_dir.chmod(0o755)


def test_serve_warns_when_the_place_database_is_missing(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("umseitig.serve.uvicorn.Server.run", lambda self: None)
    settings = settings.model_copy(update={"places_db": settings.data_dir / "places.sqlite"})
    with caplog.at_level("WARNING", logger="umseitig.serve"):
        serve(settings, with_worker=False)
    assert "UMSEITIG_PLACES_DB" in caplog.text
    assert str(settings.places_db) in caplog.text


def test_reap_orphans_waits_for_dead_children_but_not_the_worker() -> None:
    def dead_child() -> subprocess.Popen[bytes]:
        child = subprocess.Popen([sys.executable, "-c", "pass"])  # noqa: S603
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)  # dead, not yet reaped
        return child

    worker, orphan = dead_child(), dead_child()
    _reap_orphans(keep=worker.pid)
    with pytest.raises(ChildProcessError):
        os.waitpid(orphan.pid, os.WNOHANG)
    assert os.waitpid(worker.pid, os.WNOHANG)[0] == worker.pid
    _reap_orphans(keep=None)  # no child left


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


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def start_serve(port: int, **settings: str) -> subprocess.Popen[bytes]:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("UMSEITIG_")},
        "UMSEITIG_SECRET_KEY": "t" * 32,
        **{f"UMSEITIG_{k.upper()}": v for k, v in settings.items()},
    }
    exe = Path(sys.executable).parent / "umseitig"
    return subprocess.Popen(  # noqa: S603
        [str(exe), "serve", "--host", "127.0.0.1", "--port", str(port)], env=env
    )


@pytest.mark.slow
@pytest.mark.timeout(300)  # 25-35 s: real server and worker processes
def test_serve_imports_a_dropped_file_and_renders_its_preview(
    tmp_path: Path, test_photos: dict[str, list[Path]]
) -> None:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    import_dir = tmp_path / "import"
    import_dir.mkdir()
    serve = start_serve(
        port,
        data_dir=str(tmp_path),
        import_dir=str(import_dir),
        base_url=base,
        poll_seconds="1",
        stable_seconds="0",
        load_pause_seconds="1",
    )
    pids: set[int] = set()
    try:
        wait_for("/health/ready", lambda: ready(port), 20)
        with httpx2.Client(base_url=base, headers={"X-Umseitig": "1"}, timeout=10) as api:
            setup = {"username": "anna", "display_name": "Anna", "password": "password123"}
            api.post("/api/v1/setup", json={**setup, "language": "en"}).raise_for_status()
            body = {"album_name": "Test", "pairing_mode": "fronts_only", "expects_envelope": False}
            session = api.post("/api/v1/sessions", json=body)
            session.raise_for_status()
            wait_for("worker process", lambda: bool(spawned_workers(serve.pid)), 10)
            pids.update(spawned_workers(serve.pid))
            # the watcher creates the user's folder; the file goes in once it is there
            wait_for("user folder", (import_dir / "anna").is_dir, 10)
            shutil.copy(test_photos["front"][0], import_dir / "anna" / "photo.jpg")

            def previewed() -> bool:
                view = api.get(f"/api/v1/sessions/{session.json()['id']}").json()
                pairs = [p for load in view["loads"] for p in load["pairs"]]
                return bool(pairs) and (
                    api.get(f"/api/v1/sides/{pairs[0]['front']['id']}/preview/400").status_code
                    == 200
                )

            wait_for("imported file with a preview", previewed, 60)
        serve.send_signal(signal.SIGTERM)
        serve.wait(15)
        assert not any(alive(pid) for pid in pids)
    finally:
        if serve.poll() is None:
            pids.update(spawned_workers(serve.pid))
            serve.kill()
            serve.wait(10)
        for pid in pids:
            if alive(pid):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.slow
def test_serve_restarts_worker_and_stops_cleanly(tmp_path: Path) -> None:
    port = free_port()
    serve = start_serve(port, data_dir=str(tmp_path))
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
