from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.oidchelpers import FakeProvider
from tests.test_oidc import sign_in, users
from umseitig.app import create_app
from umseitig.cli import main
from umseitig.config import Settings, get_settings
from umseitig.models import AppSetting, User

SETTINGS = "/api/v1/settings/auth"
PASSWORD = {"username": "root", "password": "password123"}
SETUP = {"username": "first", "display_name": "First", "password": "password123", "language": "en"}


@pytest.fixture
def local_admin(make_user: Callable[..., User]) -> User:
    return make_user("admin", username="root")


@pytest.fixture
def oidc_admin(oidc_client: TestClient, provider: FakeProvider, local_admin: User) -> TestClient:
    oidc_client.cookies.clear()
    assert sign_in(oidc_client, provider).status_code == 303
    return oidc_client


def switch(client: TestClient, local_login: bool) -> int:
    return client.put(SETTINGS, json={"local_login": local_login}).status_code


def test_local_login_is_on_by_default(oidc_admin: TestClient) -> None:
    assert oidc_admin.get(SETTINGS).json() == {
        "local_login": True,
        "oidc_enabled": True,
        "can_disable": True,
    }
    assert oidc_admin.get("/api/v1/auth/config").json()["local_login"] is True


def test_an_oidc_admin_switches_local_login_off(oidc_admin: TestClient) -> None:
    assert switch(oidc_admin, False) == 200
    assert oidc_admin.get(SETTINGS).json()["local_login"] is False
    assert oidc_admin.get("/api/v1/auth/config").json() == {
        "oidc_enabled": True,
        "button_label": "Sign in with SSO",
        "local_login": False,
    }


def test_a_password_session_cannot_switch_it_off(
    oidc_client: TestClient, local_admin: User, db: Session
) -> None:
    assert oidc_client.post("/api/v1/auth/login", json=PASSWORD).status_code == 200
    response = oidc_client.put(SETTINGS, json={"local_login": False})
    assert response.status_code == 409
    assert response.json() == {"detail": "not_oidc_session"}
    assert oidc_client.get(SETTINGS).json()["can_disable"] is False
    assert oidc_client.get("/api/v1/auth/config").json()["local_login"] is True


def test_an_oidc_user_of_another_issuer_cannot_switch_it_off(
    oidc_admin: TestClient, db: Session
) -> None:
    alice = users(db)["alice"]
    alice.oidc_issuer = "https://old-idp.test"
    db.commit()
    assert oidc_admin.put(SETTINGS, json={"local_login": False}).json() == {
        "detail": "not_oidc_session"
    }


def test_it_cannot_be_switched_off_without_oidc(client: TestClient, local_admin: User) -> None:
    assert client.post("/api/v1/auth/login", json=PASSWORD).status_code == 200
    response = client.put(SETTINGS, json={"local_login": False}, headers={"X-Umseitig": "1"})
    assert response.status_code == 409
    assert response.json() == {"detail": "oidc_not_enabled"}


def test_the_switch_can_be_turned_back_on(oidc_admin: TestClient) -> None:
    assert switch(oidc_admin, False) == 200
    assert switch(oidc_admin, True) == 200
    assert oidc_admin.get(SETTINGS).json()["local_login"] is True


def test_the_switch_needs_an_admin(oidc_admin: TestClient, db: Session) -> None:
    alice = users(db)["alice"]
    alice.role = "editor"
    db.commit()
    assert oidc_admin.put(SETTINGS, json={"local_login": False}).status_code == 403


def test_with_local_login_off_passwords_are_refused(
    oidc_admin: TestClient, local_admin: User, db: Session
) -> None:
    assert switch(oidc_admin, False) == 200
    refused = {"detail": "local_login_disabled"}
    login = oidc_admin.post("/api/v1/auth/login", json=PASSWORD)
    assert (login.status_code, login.json()) == (403, refused)
    setup = oidc_admin.post("/api/v1/setup", json=SETUP)
    assert (setup.status_code, setup.json()) == (403, refused)
    body = {"username": "bob", "display_name": "Bob", "role": "viewer", "language": "en"}
    created = oidc_admin.post("/api/v1/users", json=body | {"password": "password123"})
    assert (created.status_code, created.json()) == (403, refused)
    reset = oidc_admin.post(
        f"/api/v1/users/{local_admin.id}/password", json={"new_password": "new-password123"}
    )
    assert (reset.status_code, reset.json()) == (403, refused)
    assert set(users(db)) == {"root", "alice"}


def test_existing_sessions_stay_when_local_login_goes_off(
    oidc_client: TestClient, provider: FakeProvider, local_admin: User
) -> None:
    other = TestClient(oidc_client.app, base_url="https://testserver", headers={"X-Umseitig": "1"})
    assert other.post("/api/v1/auth/login", json=PASSWORD).status_code == 200
    sign_in(oidc_client, provider)
    assert switch(oidc_client, False) == 200
    assert other.get("/api/v1/users/me").status_code == 200


def test_oidc_sign_in_works_with_local_login_off(
    oidc_admin: TestClient, provider: FakeProvider
) -> None:
    assert switch(oidc_admin, False) == 200
    oidc_admin.cookies.clear()
    assert sign_in(oidc_admin, provider, {"sub": "sub-2", "preferred_username": "bob"}).status_code
    assert oidc_admin.get("/api/v1/users/me").json()["username"] == "bob"


def test_a_stored_off_switch_is_ignored_when_oidc_is_not_configured(
    oidc_settings: Settings, local_admin: User, db: Session
) -> None:
    db.add(AppSetting(key="auth.local_login", value=False))
    db.commit()
    app = create_app(oidc_settings.model_copy(update={"oidc_issuer": ""}))
    plain = TestClient(app, base_url="https://testserver")
    assert plain.get("/api/v1/auth/config").json()["local_login"] is True
    assert plain.post("/api/v1/auth/login", json=PASSWORD).status_code == 200
    app.state.engine.dispose()


def test_the_last_oidc_admin_keeps_admin_while_local_login_is_off(
    oidc_admin: TestClient, provider: FakeProvider, db: Session
) -> None:
    assert switch(oidc_admin, False) == 200
    sign_in(oidc_admin, provider, {"groups": ["viewers"]})
    # root is a local admin, but it cannot sign in any more
    assert users(db)["alice"].role == "admin"


def test_an_oidc_admin_may_be_demoted_while_local_login_is_on(
    oidc_admin: TestClient, provider: FakeProvider, db: Session
) -> None:
    sign_in(oidc_admin, provider, {"groups": ["viewers"]})
    assert users(db)["alice"].role == "viewer"


def test_enable_local_login_command(
    oidc_client: TestClient,
    oidc_admin: TestClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db: Session,
) -> None:
    assert switch(oidc_admin, False) == 200
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    get_settings.cache_clear()
    try:
        assert main(["admin", "enable-local-login"]) == 0
    finally:
        get_settings.cache_clear()
    assert "Local login is enabled" in capsys.readouterr().out
    db.expire_all()
    assert db.scalars(select(AppSetting.value).where(AppSetting.key == "auth.local_login")).one()
    assert oidc_client.post("/api/v1/auth/login", json=PASSWORD).status_code == 200


def test_enable_local_login_when_it_was_never_set(
    settings: Settings, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    get_settings.cache_clear()
    try:
        assert main(["admin", "enable-local-login"]) == 0
    finally:
        get_settings.cache_clear()
