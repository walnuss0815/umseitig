import getpass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.auth.passwords import hash_password, verify_password
from umseitig.auth.sessions import create_session
from umseitig.cli import main
from umseitig.config import Settings, get_settings
from umseitig.models import LoginSession, User


@pytest.fixture
def cli_env(settings: Settings, engine: object, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", settings.database_url)
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> object:
    yield
    get_settings.cache_clear()


def add_user(db: Session, username: str, **fields: object) -> User:
    user = User(
        username=username,
        display_name=username.title(),
        password_hash=hash_password("old-password"),
        role="admin",
        language="en",
        **fields,
    )
    db.add(user)
    db.commit()
    return user


def passwords(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    asked: list[str] = []
    replies = iter(answers)

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return next(replies)

    monkeypatch.setattr(getpass, "getpass", ask)
    return asked


def test_reset_password_sets_the_password_and_ends_the_sessions(
    cli_env: None,
    db: Session,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    alice = add_user(db, "alice")
    other = add_user(db, "bob")
    create_session(db, alice)
    create_session(db, other)
    db.commit()
    asked = passwords(monkeypatch, "new-password123", "new-password123")
    assert main(["admin", "reset-password", " Alice "]) == 0
    assert asked == ["Password: ", "Repeat password: "]
    assert "alice" in capsys.readouterr().out
    db.expire_all()
    assert verify_password(db.get(User, alice.id).password_hash or "", "new-password123")  # type: ignore[union-attr]
    assert db.scalars(select(LoginSession.user_id)).all() == [other.id]
    login = client.post(
        "/api/v1/auth/login", json={"username": "alice", "password": "new-password123"}
    )
    assert login.status_code == 200


def test_reset_password_reads_the_environment_like_create_admin(
    cli_env: None, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = add_user(db, "alice")
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "from-the-env-1")
    assert main(["admin", "reset-password", "alice"]) == 0
    db.expire_all()
    assert verify_password(db.get(User, alice.id).password_hash or "", "from-the-env-1")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("answers", "message"),
    [(("new-password123", "different-123"), "do not match"), (("short", "short"), "at least")],
)
def test_reset_password_checks_the_password(
    cli_env: None,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: tuple[str, str],
    message: str,
) -> None:
    alice = add_user(db, "alice")
    passwords(monkeypatch, *answers)
    assert main(["admin", "reset-password", "alice"]) == 1
    assert message in capsys.readouterr().err
    db.expire_all()
    assert verify_password(db.get(User, alice.id).password_hash or "", "old-password")  # type: ignore[union-attr]


def test_reset_password_refuses_oidc_users(
    cli_env: None,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    user = add_user(db, "oidc", oidc_issuer="https://idp.test", oidc_subject="s")
    user.password_hash = None
    db.commit()
    passwords(monkeypatch, "new-password123", "new-password123")
    assert main(["admin", "reset-password", "oidc"]) == 1
    assert "OIDC" in capsys.readouterr().err
    db.expire_all()
    assert db.get(User, user.id).password_hash is None  # type: ignore[union-attr]


def test_reset_password_for_an_unknown_user(
    cli_env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    passwords(monkeypatch, "new-password123", "new-password123")
    assert main(["admin", "reset-password", "nobody"]) == 1
    assert "No user" in capsys.readouterr().err


def test_create_admin_force_adds_a_local_admin_when_users_exist(
    cli_env: None,
    db: Session,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    add_user(db, "oidc", oidc_issuer="https://idp.test", oidc_subject="s").password_hash = None
    db.commit()
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "rescue-password1")
    argv = ["admin", "create-admin", "--force", "--username", "Rescue", "--display-name", "R"]
    assert main(argv) == 0
    assert "rescue" in capsys.readouterr().out
    db.expire_all()
    rescue = db.scalars(select(User).where(User.username == "rescue")).one()
    assert (rescue.role, rescue.oidc_subject) == ("admin", None)
    login = client.post(
        "/api/v1/auth/login", json={"username": "rescue", "password": "rescue-password1"}
    )
    assert login.status_code == 200


def test_create_admin_without_force_still_needs_an_empty_database(
    cli_env: None,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    add_user(db, "alice")
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "rescue-password1")
    argv = ["admin", "create-admin", "--username", "rescue", "--display-name", "R"]
    assert main(argv) == 1
    assert "empty database" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("username", "display_name", "message"),
    [("alice", "A", "taken"), ("Bad Name", "A", "Invalid username"), ("x", " ", "Display name")],
)
def test_create_admin_force_checks_its_input(
    cli_env: None,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    username: str,
    display_name: str,
    message: str,
) -> None:
    add_user(db, "alice")
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "rescue-password1")
    argv = ["admin", "create-admin", "--force", "--username", username, "--display-name"]
    assert main([*argv, display_name]) == 1
    assert message in capsys.readouterr().err
    assert db.scalars(select(User.username)).all() == ["alice"]


def test_create_admin_force_checks_the_password_length(
    cli_env: None, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_user(db, "alice")
    monkeypatch.setenv("UMSEITIG_ADMIN_PASSWORD", "short")
    argv = ["admin", "create-admin", "--force", "--username", "rescue", "--display-name", "R"]
    assert main(argv) == 1
