import logging
import shutil
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from umseitig.cli import main
from umseitig.config import Settings, get_settings

NEW_USER = {
    "username": "bob",
    "display_name": "Bob",
    "role": "editor",
    "language": "de",
    "password": "password123",
}
SETUP = {"username": "alice", "display_name": "Alice", "password": "password123", "language": "de"}


def test_an_admin_creating_a_user_creates_the_import_folder(
    client: TestClient, login_as: Callable[[str], TestClient], settings: Settings
) -> None:
    login_as("admin")
    assert client.post("/api/v1/users", json=NEW_USER).status_code == 201
    assert (settings.import_dir / "bob").is_dir()


def test_an_existing_folder_is_left_alone(
    client: TestClient, login_as: Callable[[str], TestClient], settings: Settings
) -> None:
    (settings.import_dir / "bob").mkdir()
    (settings.import_dir / "bob" / "scan.jpg").write_bytes(b"x")
    login_as("admin")
    assert client.post("/api/v1/users", json=NEW_USER).status_code == 201
    assert (settings.import_dir / "bob" / "scan.jpg").read_bytes() == b"x"


def test_a_folder_that_cannot_be_made_does_not_fail_the_user(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    login_as("admin")
    shutil.rmtree(settings.import_dir)  # no parent for the user folder: mkdir fails
    with caplog.at_level(logging.WARNING):
        response = client.post("/api/v1/users", json=NEW_USER)
    assert response.status_code == 201
    assert "bob" in caplog.text
    assert [u["username"] for u in client.get("/api/v1/users").json()] == ["admin", "bob"]


def test_the_setup_creates_the_folder_of_the_first_admin(
    client: TestClient, settings: Settings
) -> None:
    assert client.post("/api/v1/setup", json=SETUP).status_code == 201
    assert (settings.import_dir / "alice").is_dir()


def test_the_command_line_admin_gets_a_folder(
    settings: Settings,
    engine: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    monkeypatch.setenv("UMSEITIG_IMPORT_DIR", str(settings.import_dir))
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "rescue-password1")
    get_settings.cache_clear()
    try:
        argv = ["create-admin", "--username", "Carol", "--display-name", "C"]
        assert main(argv) == 0
    finally:
        get_settings.cache_clear()
    assert (settings.import_dir / "carol").is_dir()
