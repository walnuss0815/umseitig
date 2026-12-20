from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.oidchelpers import ISSUER, FakeProvider
from tests.test_oidc import sign_in, users
from umseitig.app import create_app
from umseitig.auth.passwords import hash_password
from umseitig.cli import main
from umseitig.config import Settings, get_settings
from umseitig.models import AppSetting, User
from umseitig.users import routes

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
        "issuer": ISSUER,
        "can_disable": True,
        "warnings": [],
    }
    assert oidc_admin.get("/api/v1/auth/config").json()["local_login"] is True


KEPT = [{"code": "last_admin_kept", "user": "Alice Example"}]
WARNING = f"{SETTINGS}/warnings/last_admin_kept"


def kept_flag(db: Session) -> object:
    db.expire_all()
    return db.scalars(
        select(AppSetting.value).where(AppSetting.key == "auth.last_admin_kept")
    ).first()


@pytest.fixture
def kept(oidc_client: TestClient, provider: FakeProvider, db: Session) -> TestClient:
    sign_in(oidc_client, provider)
    assert oidc_client.get(SETTINGS).json()["warnings"] == []
    sign_in(oidc_client, provider, {"groups": ["viewers"]})
    assert kept_flag(db) == str(users(db)["alice"].id)
    return oidc_client


def local_session(client: TestClient) -> TestClient:
    other = TestClient(client.app, base_url="https://testserver", headers={"X-Umseitig": "1"})
    assert other.post("/api/v1/auth/login", json=PASSWORD).status_code == 200
    return other


def test_keeping_the_last_admin_names_the_user(kept: TestClient) -> None:
    assert kept.get(SETTINGS).json()["warnings"] == KEPT


def test_the_warning_goes_when_the_groups_apply_normally_again(
    kept: TestClient, provider: FakeProvider, db: Session
) -> None:
    sign_in(kept, provider)
    assert kept.get(SETTINGS).json()["warnings"] == []
    assert kept_flag(db) is None


def test_the_warning_goes_when_a_second_admin_lets_the_demotion_apply(
    kept: TestClient, provider: FakeProvider, make_user: Callable[..., User], db: Session
) -> None:
    make_user("admin", username="root")
    sign_in(kept, provider, {"groups": ["viewers"]})
    assert users(db)["alice"].role == "viewer"
    assert kept_flag(db) is None


def test_the_warning_goes_when_the_user_is_demoted_by_hand(
    kept: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    make_user("admin", username="root")
    admin = local_session(kept)
    alice = users(db)["alice"].id
    assert admin.patch(f"/api/v1/users/{alice}", json={"role": "editor"}).status_code == 200
    assert kept_flag(db) is None
    assert admin.get(SETTINGS).json()["warnings"] == []


def test_the_warning_goes_when_the_user_is_disabled_by_hand(
    kept: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    make_user("admin", username="root")
    admin = local_session(kept)
    alice = users(db)["alice"].id
    assert admin.patch(f"/api/v1/users/{alice}", json={"disabled": True}).status_code == 200
    assert kept_flag(db) is None


def test_a_warning_about_somebody_who_is_no_admin_any_more_is_not_shown(
    kept: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    make_user("admin", username="root")
    users(db)["alice"].role = "viewer"
    db.commit()
    assert local_session(kept).get(SETTINGS).json()["warnings"] == []


def test_an_admin_dismisses_the_warning(kept: TestClient, db: Session) -> None:
    assert kept.delete(WARNING).status_code == 204
    assert kept.get(SETTINGS).json()["warnings"] == []
    assert kept_flag(db) is None
    assert kept.delete(WARNING).status_code == 204


def test_dismissing_needs_an_admin(
    kept: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    make_user("viewer", username="vera")
    viewer = TestClient(kept.app, base_url="https://testserver", headers={"X-Umseitig": "1"})
    assert (
        viewer.post("/api/v1/auth/login", json={"username": "vera", "password": "password123"})
    ).status_code == 200
    assert viewer.delete(WARNING).status_code == 403
    assert kept_flag(db) is not None


def test_the_user_list_marks_oidc_users(oidc_admin: TestClient) -> None:
    marked = {u["username"]: u["oidc"] for u in oidc_admin.get("/api/v1/users").json()}
    assert marked == {"root": False, "alice": True}


def test_an_oidc_admin_switches_local_login_off(oidc_admin: TestClient) -> None:
    assert switch(oidc_admin, False) == 200
    assert oidc_admin.get(SETTINGS).json()["local_login"] is False
    assert oidc_admin.get("/api/v1/auth/config").json() == {
        "oidc_enabled": True,
        "button_label": "",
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


def test_the_last_oidc_admin_cannot_be_demoted_or_disabled_while_local_login_is_off(
    oidc_admin: TestClient, local_admin: User, db: Session
) -> None:
    own = oidc_admin.get("/api/v1/users/me").json()["id"]
    assert switch(oidc_admin, False) == 200
    for change in ({"role": "editor"}, {"disabled": True}):
        response = oidc_admin.patch(f"/api/v1/users/{own}", json=change)
        assert (response.status_code, response.json()) == (409, {"detail": "last_admin"})
    assert users(db)["alice"].role == "admin"


def test_a_local_admin_may_still_be_demoted_while_local_login_is_off(
    oidc_admin: TestClient, local_admin: User, db: Session
) -> None:
    assert switch(oidc_admin, False) == 200
    response = oidc_admin.patch(f"/api/v1/users/{local_admin.id}", json={"role": "editor"})
    assert response.status_code == 200


def test_the_oidc_admin_may_be_demoted_while_local_login_is_on(
    oidc_admin: TestClient, local_admin: User
) -> None:
    own = oidc_admin.get("/api/v1/users/me").json()["id"]
    assert oidc_admin.patch(f"/api/v1/users/{own}", json={"role": "editor"}).status_code == 200


def test_another_oidc_admin_makes_a_demotion_fine_while_local_login_is_off(
    oidc_admin: TestClient, provider: FakeProvider, local_admin: User, db: Session
) -> None:
    other = TestClient(oidc_admin.app, base_url="https://testserver", headers={"X-Umseitig": "1"})
    sign_in(other, provider, {"sub": "sub-2", "preferred_username": "bob"})
    assert switch(oidc_admin, False) == 200
    own = oidc_admin.get("/api/v1/users/me").json()["id"]
    assert oidc_admin.patch(f"/api/v1/users/{own}", json={"role": "editor"}).status_code == 200
    # bob is now the last one
    bob = other.get("/api/v1/users/me").json()["id"]
    assert other.patch(f"/api/v1/users/{bob}", json={"disabled": True}).status_code == 409


def test_an_admin_of_another_provider_does_not_count_while_local_login_is_off(
    oidc_admin: TestClient, db: Session
) -> None:
    db.add(
        User(
            username="old",
            display_name="Old",
            role="admin",
            language="en",
            oidc_issuer="https://old-idp.test",
            oidc_subject="sub-9",
        )
    )
    db.commit()
    assert switch(oidc_admin, False) == 200
    own = oidc_admin.get("/api/v1/users/me").json()["id"]
    assert oidc_admin.patch(f"/api/v1/users/{own}", json={"role": "editor"}).status_code == 409


def test_the_recount_after_a_demotion_filters_the_same_way(
    oidc_admin: TestClient, local_admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert switch(oidc_admin, False) == 200
    own = oidc_admin.get("/api/v1/users/me").json()["id"]
    # as if a concurrent change slipped past the first check: only the recount can refuse now,
    # and the local admin, who cannot sign in, must not count
    monkeypatch.setattr(routes, "is_last_admin", lambda *args: False)
    response = oidc_admin.patch(f"/api/v1/users/{own}", json={"role": "editor"})
    assert (response.status_code, response.json()) == (409, {"detail": "last_admin"})


def test_a_user_with_a_password_is_not_an_oidc_session(oidc_admin: TestClient, db: Session) -> None:
    alice = users(db)["alice"]
    alice.password_hash = hash_password("password123")
    db.commit()
    assert oidc_admin.put(SETTINGS, json={"local_login": False}).json() == {
        "detail": "not_oidc_session"
    }
    assert oidc_admin.get(SETTINGS).json()["can_disable"] is False


def test_own_password_change_is_refused_while_local_login_is_off(
    oidc_admin: TestClient, local_admin: User
) -> None:
    assert switch(oidc_admin, False) == 200
    response = oidc_admin.post(
        "/api/v1/users/me/password",
        json={"current_password": "password123", "new_password": "new-password123"},
    )
    assert (response.status_code, response.json()) == (403, {"detail": "local_login_disabled"})
