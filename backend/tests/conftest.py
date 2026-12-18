import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from umseitig.app import create_app
from umseitig.config import Settings
from umseitig.db import make_engine, migrate

TEST_DATABASE_URL = "UMSEITIG_TEST_DATABASE_URL"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [n for n in os.environ if n.startswith("UMSEITIG_") and n != TEST_DATABASE_URL]:
        monkeypatch.delenv(name)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    dirs = {name: tmp_path / name for name in ("data", "import", "export")}
    for d in dirs.values():
        d.mkdir()
    return Settings(
        secret_key="t" * 32,
        data_dir=dirs["data"],
        import_dir=dirs["import"],
        export_dir=dirs["export"],
        database_url=os.environ.get(TEST_DATABASE_URL, ""),
    )


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    engine = make_engine(settings.database_url)
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
    migrate(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def client(settings: Settings, engine: Engine) -> Iterator[TestClient]:
    app = create_app(settings)
    yield TestClient(app)
    app.state.engine.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session
