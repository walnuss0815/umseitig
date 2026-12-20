import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from umseitig.app import create_app
from umseitig.auth import setup
from umseitig.auth.sessions import COOKIE_NAME, create_session, resolve_session
from umseitig.cli import main
from umseitig.config import Settings, get_settings
from umseitig.models import LoginSession, User

SETUP = {"username": "alice", "display_name": "Alice", "password": "password123", "language": "de"}
CREDENTIALS = {"username": "alice", "password": "password123"}
CSRF = {"X-Umseitig": "1"}


def test_setup_flow(client: TestClient) -> None:
    assert client.get("/api/v1/setup").json() == {"needed": True}
    response = client.post("/api/v1/setup", json=SETUP)
    assert response.status_code == 201
    assert response.json()["role"] == "admin"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Secure" in cookie
    assert client.get("/api/v1/users/me").json() == {
        "id": response.json()["id"],
        "username": "alice",
        "display_name": "Alice",
        "email": None,
        "role": "admin",
        "language": "de",
        "disabled": False,
        "oidc": False,
    }
    assert client.get("/api/v1/setup").json() == {"needed": False}
    again = client.post("/api/v1/setup", json=SETUP)
    assert again.status_code == 409
    assert again.json() == {"detail": "setup_done"}


@pytest.mark.parametrize("username", ["Alice", "a b", "", "a" * 33])
def test_setup_rejects_bad_username(client: TestClient, username: str) -> None:
    response = client.post("/api/v1/setup", json={**SETUP, "username": username})
    assert response.status_code == 422


def test_login_and_logout(client: TestClient, make_user: Callable[..., User]) -> None:
    make_user("editor", username="alice")
    assert client.get("/api/v1/users/me").status_code == 401
    assert client.get("/api/v1/users/me").json() == {"detail": "not_authenticated"}
    response = client.post("/api/v1/auth/login", json=CREDENTIALS)
    assert response.status_code == 200
    assert response.json()["role"] == "editor"
    assert client.get("/api/v1/users/me").status_code == 200
    assert client.post("/api/v1/auth/logout", headers=CSRF).status_code == 204
    assert client.get("/api/v1/users/me").status_code == 401


def test_login_normalises_username(client: TestClient, make_user: Callable[..., User]) -> None:
    make_user("viewer", username="alice")
    response = client.post("/api/v1/auth/login", json={**CREDENTIALS, "username": " Alice "})
    assert response.status_code == 200


def test_login_rejects_disabled_user(
    client: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    user = make_user("viewer", username="alice")
    user.disabled_at = datetime.now(UTC)
    db.commit()
    assert client.post("/api/v1/auth/login", json=CREDENTIALS).status_code == 401


def test_wrong_password_and_unknown_user_same_response(
    client: TestClient, make_user: Callable[..., User]
) -> None:
    make_user("viewer", username="alice")
    wrong = client.post("/api/v1/auth/login", json={**CREDENTIALS, "password": "nope-nope"})
    unknown = client.post("/api/v1/auth/login", json={**CREDENTIALS, "username": "bob"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "invalid_credentials"}


def test_rate_limit_returns_429(client: TestClient, make_user: Callable[..., User]) -> None:
    make_user("viewer", username="alice")
    for _ in range(5):
        wrong = client.post("/api/v1/auth/login", json={**CREDENTIALS, "password": "nope-nope"})
        assert wrong.status_code == 401
    blocked = client.post("/api/v1/auth/login", json=CREDENTIALS)
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "1"


def test_csrf(client: TestClient, make_user: Callable[..., User]) -> None:
    make_user("viewer", username="alice")
    client.post("/api/v1/auth/login", json=CREDENTIALS)
    plain = client.post("/api/v1/auth/logout", headers={"Content-Type": "text/plain"})
    assert plain.status_code == 403
    assert plain.json() == {"detail": "csrf"}
    ok = client.post("/api/v1/auth/logout", headers={"Content-Type": "text/plain", **CSRF})
    assert ok.status_code == 204


def test_session_expiry(client: TestClient, make_user: Callable[..., User], db: Session) -> None:
    make_user("viewer", username="alice")
    client.post("/api/v1/auth/login", json=CREDENTIALS)
    db.execute(update(LoginSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert client.get("/api/v1/users/me").status_code == 401


def test_session_extended_only_when_stale(db: Session, make_user: Callable[..., User]) -> None:
    user = make_user("viewer")
    token = create_session(db, user)
    db.commit()
    row = db.scalars(select(LoginSession)).one()
    first_expiry = row.expires_at
    soon = row.last_used_at + timedelta(seconds=30)
    assert resolve_session(db, token, soon) == user
    assert row.expires_at == first_expiry
    later = row.last_used_at + timedelta(seconds=120)
    assert resolve_session(db, token, later) == user
    assert row.expires_at == later + timedelta(days=30)
    assert row.last_used_at == later


def test_disabled_user_session_rejected(db: Session, make_user: Callable[..., User]) -> None:
    user = make_user("viewer")
    token = create_session(db, user)
    user.disabled_at = datetime.now(UTC)
    db.commit()
    assert resolve_session(db, token, datetime.now(UTC)) is None


def test_cookie_not_secure_on_plain_http(
    settings: Settings, engine: Engine, make_user: Callable[..., User]
) -> None:
    make_user("viewer", username="alice")
    plain = settings.model_copy(update={"base_url": "http://192.168.1.5:8080"})
    app = create_app(plain)
    response = TestClient(app).post("/api/v1/auth/login", json=CREDENTIALS)
    app.state.engine.dispose()
    assert response.status_code == 200
    assert "secure" not in response.headers["set-cookie"].lower()


def test_create_admin_cli(
    settings: Settings,
    engine: Engine,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "password123")
    get_settings.cache_clear()
    argv = ["create-admin", "--username", "Root", "--display-name", "Root", "--language", "de"]
    try:
        assert main(argv) == 0
        user = db.scalars(select(User)).one()
        assert (user.username, user.role, user.language) == ("root", "admin", "de")
        assert user.password_hash
        assert "password123" not in user.password_hash
        assert main(argv) == 1
    finally:
        get_settings.cache_clear()
    assert "password123" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("path", "body", "table"),
    [
        ("/api/v1/auth/login", CREDENTIALS, LoginSession),
        ("/api/v1/setup", SETUP, User),
    ],
)
def test_committed_before_response_starts(
    settings: Settings,
    engine: Engine,
    make_user: Callable[..., User],
    path: str,
    body: dict[str, str],
    table: type[LoginSession | User],
) -> None:
    if path.endswith("/login"):
        make_user("viewer", username="alice")
    app = create_app(settings)
    seen: list[int] = []

    async def spy(scope: Any, receive: Any, send: Any) -> None:
        async def spying_send(message: Any) -> None:
            if message["type"] == "http.response.start" and scope["path"] == path:
                with Session(engine) as other:
                    seen.append(len(other.scalars(select(table)).all()))
            await send(message)

        await app(scope, receive, spying_send)

    response = TestClient(spy, base_url="https://testserver").post(path, json=body)
    app.state.engine.dispose()
    assert response.status_code in (200, 201)
    assert seen == [1]


def test_only_hash_stored(client: TestClient, make_user: Callable[..., User], db: Session) -> None:
    make_user("viewer", username="alice")
    client.post("/api/v1/auth/login", json=CREDENTIALS)
    token = client.cookies[COOKIE_NAME]
    stored = db.scalars(select(LoginSession.token_hash)).one()
    assert token != stored
    assert stored == hashlib.sha256(token.encode()).hexdigest()


def test_attacker_cannot_lock_out_the_owner(
    client: TestClient, make_user: Callable[..., User]
) -> None:
    make_user("viewer", username="alice")
    attacker = TestClient(client.app, base_url="https://testserver", client=("6.6.6.6", 1))
    for _ in range(5):
        wrong = attacker.post("/api/v1/auth/login", json={**CREDENTIALS, "password": "nope-nope"})
        assert wrong.status_code == 401
    assert attacker.post("/api/v1/auth/login", json=CREDENTIALS).status_code == 429
    assert client.post("/api/v1/auth/login", json=CREDENTIALS).status_code == 200


@pytest.fixture
def racing_setup(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    # another request creates the first user between the existence check and the insert
    real = setup.users_exist

    def users_exist(db: Session) -> bool:
        found = real(db)
        with Session(engine) as other:
            other.add(User(username="bob", display_name="Bob", role="admin", language="en"))
            other.commit()
        return found

    monkeypatch.setattr(setup, "users_exist", users_exist)


def test_setup_rejects_a_first_user_created_meanwhile(
    client: TestClient, engine: Engine, racing_setup: None
) -> None:
    assert client.post("/api/v1/setup", json=SETUP).status_code == 409
    with Session(engine) as other:
        assert other.scalars(select(User.username)).all() == ["bob"]


def test_create_admin_cli_rolls_back_a_lost_race(
    settings: Settings,
    engine: Engine,
    racing_setup: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "password123")
    get_settings.cache_clear()
    try:
        assert main(["create-admin", "--username", "root", "--display-name", "Root"]) == 1
    finally:
        get_settings.cache_clear()
    with Session(engine) as other:
        assert other.scalars(select(User.username)).all() == ["bob"]


@pytest.mark.parametrize("display_name", ["", "   ", "x" * 101])
def test_create_admin_cli_checks_the_display_name(
    settings: Settings,
    engine: Engine,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    display_name: str,
) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "password123")
    get_settings.cache_clear()
    try:
        assert main(["create-admin", "--username", "root", "--display-name", display_name]) == 1
    finally:
        get_settings.cache_clear()
    assert db.scalars(select(User)).all() == []
