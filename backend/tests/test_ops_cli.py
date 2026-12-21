import os
import signal
import subprocess
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from umseitig import cli
from umseitig import db as db_module
from umseitig import serve as serve_module
from umseitig.config import Settings
from umseitig.db import make_engine, migrate, wait_for_head
from umseitig.jobs import heartbeat
from umseitig.jobs import worker as worker_module

POSTGRES_URL = "postgresql+psycopg://u:p@localhost/db"


def use(monkeypatch: pytest.MonkeyPatch, settings: Settings, **update: object) -> Settings:
    settings = settings.model_copy(update=update)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    return settings


@pytest.mark.parametrize("argv", [["serve", "--no-worker"], ["worker"]])
def test_separate_modes_refuse_sqlite(
    argv: list[str],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use(monkeypatch, settings, database_url=f"sqlite:///{settings.data_dir}/u.db")
    started: list[str] = []
    monkeypatch.setattr(serve_module, "serve", lambda *a, **k: started.append("serve"))
    monkeypatch.setattr(worker_module, "run_worker", lambda *a, **k: started.append("worker"))
    assert cli.main(argv) == 2
    assert started == []
    assert "PostgreSQL" in capsys.readouterr().err


def test_combined_serve_accepts_sqlite(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, settings, database_url=f"sqlite:///{settings.data_dir}/u.db")
    started: list[object] = []
    monkeypatch.setattr(serve_module, "serve", lambda *a, **k: started.append(k))
    assert cli.main(["serve"]) == 0
    assert len(started) == 1


def test_no_worker_serve_accepts_postgres(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, settings, database_url=POSTGRES_URL)
    started: list[object] = []
    monkeypatch.setattr(serve_module, "serve", lambda *a, **k: started.append(k))
    assert cli.main(["serve", "--no-worker"]) == 0
    assert len(started) == 1


def test_worker_waits_for_head_before_running(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, settings, database_url=POSTGRES_URL)
    calls: list[str] = []

    def wait(url: str, **_: object) -> bool:
        calls.append("wait")
        return True

    monkeypatch.setattr(db_module, "wait_for_head", wait)
    monkeypatch.setattr(worker_module, "run_worker", lambda *a, **k: calls.append("run"))
    assert cli.main(["worker"]) == 0
    assert calls == ["wait", "run"]


def test_wait_for_head_polls_until_migrated(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    url = f"sqlite:///{tmp_path}/w.db"
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            migrate(url)

    with caplog.at_level("INFO"):
        wait_for_head(url, poll=0.5, sleep=sleep)
    assert sleeps == [0.5, 0.5]
    assert "waiting" in caplog.text


def test_wait_for_head_returns_at_once_when_migrated(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/w.db"
    migrate(url)
    wait_for_head(url, poll=0.5, sleep=lambda _: pytest.fail("slept"))


def test_wait_for_head_survives_an_unreachable_database(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/missing/w.db"
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        (tmp_path / "missing").mkdir(exist_ok=True)
        migrate(url)

    wait_for_head(url, poll=0.5, sleep=sleep)
    assert sleeps == [0.5]


def test_check_heartbeat_exit_codes(
    settings: Settings, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, settings)
    monkeypatch.setattr("socket.gethostname", lambda: "pod")
    assert cli.main(["worker", "--check-heartbeat"]) == 1
    heartbeat.beat(engine, "pod:7", datetime.now(UTC))
    assert cli.main(["worker", "--check-heartbeat"]) == 0
    # a heartbeat of another host does not count
    monkeypatch.setattr("socket.gethostname", lambda: "elsewhere")
    assert cli.main(["worker", "--check-heartbeat"]) == 1


def test_check_heartbeat_passes_while_the_worker_waits_for_head(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    use(monkeypatch, settings, database_url=f"sqlite:///{tmp_path}/empty.db")
    assert cli.main(["worker", "--check-heartbeat"]) == 0


def test_check_heartbeat_fails_when_the_database_is_ahead_of_the_image(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = f"sqlite:///{tmp_path}/ahead.db"
    migrate(url)
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = 'from_a_newer_image'"))
    engine.dispose()
    use(monkeypatch, settings, database_url=url)
    assert cli.main(["worker", "--check-heartbeat"]) == 1


def test_check_heartbeat_fails_when_the_database_is_unreachable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    use(monkeypatch, settings, database_url=f"sqlite:///{tmp_path}/missing/x.db")
    assert cli.main(["worker", "--check-heartbeat"]) == 1


def test_wait_for_head_logs_the_last_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    url = f"sqlite:///{tmp_path}/missing/w.db"

    def sleep(_: float) -> None:
        (tmp_path / "missing").mkdir(exist_ok=True)
        migrate(url)

    with caplog.at_level("INFO"):
        wait_for_head(url, poll=0.5, sleep=sleep)
    assert "OperationalError" in caplog.text


def test_probe_does_not_import_the_app_or_the_worker(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/probe.db"
    migrate(url)
    code = (
        "import sys\n"
        "from umseitig import cli\n"
        "assert cli.main(['worker', '--check-heartbeat']) == 1\n"
        "heavy = ['PIL', 'numpy', 'cv2', 'pypdfium2', 'uvicorn', 'argon2', 'umseitig.app',\n"
        "         'umseitig.serve', 'umseitig.jobs.worker']\n"
        "loaded = [m for m in heavy if m in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("UMSEITIG_")},
        "UMSEITIG_SECRET_KEY": "t" * 32,
        "UMSEITIG_DATABASE_URL": url,
    }
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_worker_stops_on_signals(
    sig: signal.Signals, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, settings, database_url=POSTGRES_URL)
    monkeypatch.setattr(db_module, "wait_for_head", lambda url, **kw: True)
    stops: list[threading.Event] = []

    def fake_worker(_settings: Settings, *, stop: threading.Event, **_: object) -> None:
        assert not stop.is_set()
        os.kill(os.getpid(), sig)
        stops.append(stop)

    monkeypatch.setattr(worker_module, "run_worker", fake_worker)
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        assert cli.main(["worker"]) == 0
    finally:
        for s, handler in saved.items():
            signal.signal(s, handler)
    assert stops[0].is_set()


def test_wait_for_head_ends_when_stopped(tmp_path: Path) -> None:
    stop = threading.Event()
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        stop.set()

    assert not wait_for_head(f"sqlite:///{tmp_path}/w.db", poll=0.5, sleep=sleep, stop=stop)
    assert sleeps == [0.5]
