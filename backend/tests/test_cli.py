import pytest

from umseitig import cli
from umseitig import serve as serve_module
from umseitig.config import Settings


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["serve"], {"host": "0.0.0.0", "port": 8080, "with_worker": True}),  # noqa: S104
        (
            ["serve", "--no-worker", "--port", "9000"],
            {"host": "0.0.0.0", "port": 9000, "with_worker": False},  # noqa: S104
        ),
    ],
)
def test_serve_command(
    argv: list[str],
    expected: dict[str, object],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Settings, dict[str, object]]] = []
    # the separate mode refuses SQLite
    settings = settings.model_copy(update={"database_url": "postgresql+psycopg://u:p@db/umseitig"})
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(serve_module, "serve", lambda s, **kw: calls.append((s, kw)))
    assert cli.main(argv) == 0
    assert calls == [(settings, expected)]
