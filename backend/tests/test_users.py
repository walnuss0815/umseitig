import threading
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from umseitig.models import User
from umseitig.users import routes
from umseitig.users.routes import ProfileIn

NEW_USER = {
    "username": "bob",
    "display_name": "Bob",
    "role": "editor",
    "language": "de",
    "password": "password123",
}


def test_admin_creates_user(client: TestClient, login_as: Callable[[str], TestClient]) -> None:
    login_as("admin")
    response = client.post("/api/v1/users", json=NEW_USER)
    assert response.status_code == 201
    assert response.json()["role"] == "editor"
    assert response.json()["email"] is None
    assert [u["username"] for u in client.get("/api/v1/users").json()] == ["admin", "bob"]
    client.cookies.clear()
    login = client.post("/api/v1/auth/login", json={"username": "bob", "password": "password123"})
    assert login.status_code == 200


def test_duplicate_username_409(client: TestClient, login_as: Callable[[str], TestClient]) -> None:
    login_as("admin")
    assert client.post("/api/v1/users", json=NEW_USER).status_code == 201
    response = client.post("/api/v1/users", json=NEW_USER)
    assert response.status_code == 409
    assert response.json() == {"detail": "username_taken"}


def test_short_password_422(client: TestClient, login_as: Callable[[str], TestClient]) -> None:
    login_as("admin")
    assert client.post("/api/v1/users", json={**NEW_USER, "password": "short"}).status_code == 422
    other = client.post("/api/v1/users", json=NEW_USER).json()["id"]
    assert (
        client.post(f"/api/v1/users/{other}/password", json={"new_password": "short"}).status_code
        == 422
    )


def test_last_admin_cannot_be_demoted_or_disabled(
    client: TestClient, login_as: Callable[[str], TestClient], make_user: Callable[..., User]
) -> None:
    login_as("admin")
    own = client.get("/api/v1/users/me").json()["id"]
    for change in ({"role": "editor"}, {"disabled": True}):
        response = client.patch(f"/api/v1/users/{own}", json=change)
        assert response.status_code == 409
        assert response.json() == {"detail": "last_admin"}
    make_user("admin", username="second")
    assert client.patch(f"/api/v1/users/{own}", json={"role": "editor"}).status_code == 200


def test_concurrent_demotions_leave_one_admin(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_as("admin")
    own = client.get("/api/v1/users/me").json()["id"]
    second = make_user("admin", username="second")
    other = TestClient(client.app, base_url="https://testserver", headers={"X-Umseitig": "1"})
    credentials = {"username": "second", "password": "password123"}
    assert other.post("/api/v1/auth/login", json=credentials).status_code == 200

    first_inside = threading.Event()
    release = threading.Event()
    real = routes._apply

    def apply(user: User, body: ProfileIn) -> None:
        # the first request stops after it counted two admins; later ones pass
        if not first_inside.is_set():
            first_inside.set()
            assert release.wait(10)
        real(user, body)

    monkeypatch.setattr(routes, "_apply", apply)
    statuses: list[int] = []

    def demote(who: TestClient, target: str) -> None:
        statuses.append(who.patch(f"/api/v1/users/{target}", json={"role": "editor"}).status_code)

    first = threading.Thread(target=demote, args=(client, str(second.id)))
    first.start()
    assert first_inside.wait(10)
    # PostgreSQL: waits on the admin row locks; SQLite: runs to the end
    racer = threading.Thread(target=demote, args=(other, own))
    racer.start()
    racer.join(1.0)
    release.set()
    first.join(10)
    racer.join(10)
    assert not first.is_alive()
    assert not racer.is_alive()
    assert sorted(statuses) == [200, 409]
    with Session(engine) as check:
        active = select(func.count(User.id)).where(User.role == "admin", User.disabled_at.is_(None))
        assert check.scalar(active) == 1


def test_disabled_user_session_rejected(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
) -> None:
    editor = make_user("editor")
    editor_client = TestClient(client.app, base_url="https://testserver")
    credentials = {"username": "editor", "password": "password123"}
    assert editor_client.post("/api/v1/auth/login", json=credentials).status_code == 200
    login_as("admin")
    assert client.patch(f"/api/v1/users/{editor.id}", json={"disabled": True}).status_code == 200
    assert editor_client.get("/api/v1/users/me").status_code == 401
    assert editor_client.post("/api/v1/auth/login", json=credentials).status_code == 401
    assert client.patch(f"/api/v1/users/{editor.id}", json={"disabled": False}).status_code == 200
    assert editor_client.post("/api/v1/auth/login", json=credentials).status_code == 200
    assert editor_client.get("/api/v1/users/me").status_code == 200


def test_own_password_change_ends_other_sessions(
    client: TestClient, make_user: Callable[..., User]
) -> None:
    make_user("viewer", username="alice")
    other = TestClient(client.app, base_url="https://testserver")
    credentials = {"username": "alice", "password": "password123"}
    assert client.post("/api/v1/auth/login", json=credentials).status_code == 200
    assert other.post("/api/v1/auth/login", json=credentials).status_code == 200
    wrong = client.post(
        "/api/v1/users/me/password",
        json={"current_password": "nope-nope", "new_password": "new-password123"},
    )
    assert wrong.status_code == 400
    assert wrong.json() == {"detail": "wrong_password"}
    changed = client.post(
        "/api/v1/users/me/password",
        json={"current_password": "password123", "new_password": "new-password123"},
    )
    assert changed.status_code == 204
    assert other.get("/api/v1/users/me").status_code == 401
    assert client.get("/api/v1/users/me").status_code == 200
    relogin = {"username": "alice", "password": "new-password123"}
    assert other.post("/api/v1/auth/login", json=relogin).status_code == 200


def test_own_password_guesses_are_rate_limited(
    client: TestClient, make_user: Callable[..., User]
) -> None:
    make_user("viewer", username="alice")
    client.post("/api/v1/auth/login", json={"username": "alice", "password": "password123"})
    client.headers["X-Umseitig"] = "1"
    body = {"current_password": "password123", "new_password": "new-password123"}
    for _ in range(5):
        wrong = client.post("/api/v1/users/me/password", json={**body, "current_password": "no"})
        assert wrong.status_code == 400
    blocked = client.post("/api/v1/users/me/password", json=body)
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "1"


def test_profile_update_language(client: TestClient, login_as: Callable[[str], TestClient]) -> None:
    login_as("viewer")
    response = client.patch("/api/v1/users/me", json={"language": "de", "email": "v@example.org"})
    assert response.status_code == 200
    assert response.json()["language"] == "de"
    assert response.json()["email"] == "v@example.org"
    assert client.patch("/api/v1/users/me", json={"language": "fr"}).status_code == 422
    cleared = client.patch("/api/v1/users/me", json={"email": None})
    assert cleared.json()["email"] is None
    assert cleared.json()["language"] == "de"


def test_admin_password_reset_ends_sessions(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
) -> None:
    target = make_user("editor")
    other = TestClient(client.app, base_url="https://testserver")
    credentials = {"username": "editor", "password": "password123"}
    assert other.post("/api/v1/auth/login", json=credentials).status_code == 200
    login_as("admin")
    reset = client.post(f"/api/v1/users/{target.id}/password", json={"new_password": "reset-12345"})
    assert reset.status_code == 204
    assert other.get("/api/v1/users/me").status_code == 401
    relogin = {"username": "editor", "password": "reset-12345"}
    assert other.post("/api/v1/auth/login", json=relogin).status_code == 200
