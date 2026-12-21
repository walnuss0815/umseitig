import faulthandler
import os
import signal
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from tests.oidchelpers import BASE_URL, CLIENT_ID, CLIENT_SECRET, ISSUER, FakeProvider
from tests.photos.generate import generate
from umseitig.app import create_app
from umseitig.auth.oidc import OidcClient
from umseitig.auth.passwords import hash_password
from umseitig.config import Settings
from umseitig.db import make_engine, migrate
from umseitig.models import User

TEST_DATABASE_URL = "UMSEITIG_TEST_DATABASE_URL"


@pytest.fixture(scope="session")
def test_photos(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[Path]]:
    return generate(tmp_path_factory.mktemp("photos"))


@pytest.fixture(autouse=True)
def _no_hang() -> Iterator[None]:
    # a stuck test (a retry loop, a child process) must end the run instead of blocking it forever
    faulthandler.dump_traceback_later(120, exit=True)
    yield
    faulthandler.cancel_dump_traceback_later()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [n for n in os.environ if n.startswith("UMSEITIG_") and n != TEST_DATABASE_URL]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _restore_signal_handlers() -> Iterator[None]:
    # serve() and the worker install SIGTERM/SIGINT handlers; a leak swallows a later `timeout`
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    dirs = {name: tmp_path / name for name in ("data", "import")}
    for d in dirs.values():
        d.mkdir()
    return Settings(
        secret_key="t" * 32,
        data_dir=dirs["data"],
        import_dir=dirs["import"],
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
    yield TestClient(app, base_url="https://testserver")
    app.state.engine.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def make_user(db: Session) -> Callable[..., User]:
    def make(
        role: str,
        *,
        username: str | None = None,
        password: str = "password123",  # noqa: S107
    ) -> User:
        user = User(
            username=username or role,
            display_name=role.title(),
            password_hash=hash_password(password),
            role=role,
            language="en",
        )
        db.add(user)
        db.commit()
        return user

    return make


@pytest.fixture
def login_as(client: TestClient, make_user: Callable[..., User]) -> Callable[[str], TestClient]:
    def login(role: str) -> TestClient:
        user = make_user(role)
        response = client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": "password123"}
        )
        assert response.status_code == 200
        client.headers["X-Umseitig"] = "1"
        return client

    return login


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def oidc_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "base_url": BASE_URL,
            "oidc_issuer": ISSUER,
            "oidc_client_id": CLIENT_ID,
            "oidc_client_secret": SecretStr(CLIENT_SECRET),
            "oidc_admin_groups": ["admins"],
            "oidc_editor_groups": ["editors"],
            "oidc_viewer_groups": ["viewers"],
        }
    )


@pytest.fixture
def oidc_client(
    oidc_settings: Settings, engine: Engine, provider: FakeProvider
) -> Iterator[TestClient]:
    app = create_app(oidc_settings)
    app.state.oidc = OidcClient(oidc_settings, transport=provider.transport)
    yield TestClient(app, base_url="https://testserver", headers={"X-Umseitig": "1"})
    app.state.engine.dispose()
