from collections.abc import Callable

from fastapi.testclient import TestClient

from umseitig.models import User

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
