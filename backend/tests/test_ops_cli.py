import os
import signal
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from umseitig import cli
from umseitig.config import Settings
from umseitig.db import migrate, wait_for_head
from umseitig.jobs import heartbeat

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
    monkeypatch.setattr(cli, "serve", lambda *a, **k: started.append("serve"))
    monkeypatch.setattr(cli, "run_worker", lambda *a, **k: started.append("worker"))
    assert cli.main(argv) == 2
    assert started == []
    assert "PostgreSQL" in capsys.readouterr().err


def test_combined_serve_accepts_sqlite(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, settings, database_url=f"sqlite:///{settings.data_dir}/u.db")
    started: list[object] = []
    monkeypatch.setattr(cli, "serve", lambda *a, **k: started.append(k))
    assert cli.main(["serve"]) == 0
    assert len(started) == 1


def test_no_worker_serve_accepts_postgres(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, settings, database_url=POSTGRES_URL)
    started: list[object] = []
    monkeypatch.setattr(cli, "serve", lambda *a, **k: started.append(k))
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

    monkeypatch.setattr(cli, "wait_for_head", wait)
    monkeypatch.setattr(cli, "run_worker", lambda *a, **k: calls.append("run"))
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


def test_check_heartbeat_does_not_need_migrations(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = f"sqlite:///{tmp_path}/empty.db"
    use(monkeypatch, settings, database_url=url)
    assert cli.main(["worker", "--check-heartbeat"]) == 1


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_worker_stops_on_signals(
    sig: signal.Signals, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(monkeypatch, settings, database_url=POSTGRES_URL)
    monkeypatch.setattr(cli, "wait_for_head", lambda url, **kw: True)
    stops: list[threading.Event] = []

    def fake_worker(_settings: Settings, *, stop: threading.Event, **_: object) -> None:
        assert not stop.is_set()
        os.kill(os.getpid(), sig)
        stops.append(stop)

    monkeypatch.setattr(cli, "run_worker", fake_worker)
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
