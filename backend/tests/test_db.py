from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from umseitig.app import create_app
from umseitig.cli import main
from umseitig.config import Settings, get_settings
from umseitig.db import Base, check_migrations, make_engine
from umseitig.models import Job, User


def make_user(username: str = "anna", **kwargs: object) -> User:
    fields: dict[str, object] = {
        "username": username,
        "display_name": username,
        "role": "viewer",
        "language": "en",
    }
    return User(**{**fields, **kwargs})


def test_migrations_at_head(engine: Engine) -> None:
    assert check_migrations(engine) is True


def test_migrations_match_models(engine: Engine) -> None:
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []


@pytest.mark.parametrize(("field", "value"), [("role", "owner"), ("language", "fr")])
def test_check_constraints(db: Session, field: str, value: str) -> None:
    db.add(make_user(**{field: value}))
    with pytest.raises(IntegrityError):
        db.flush()


def test_username_unique(db: Session) -> None:
    db.add(make_user())
    db.flush()
    db.add(make_user())
    with pytest.raises(IntegrityError):
        db.flush()


def test_oidc_pair_unique(db: Session) -> None:
    db.add(make_user("a", oidc_issuer="https://idp", oidc_subject="1"))
    db.add(make_user("b", oidc_issuer="https://idp", oidc_subject="2"))
    db.add(make_user("c", oidc_issuer="https://other", oidc_subject="1"))
    db.flush()
    db.add(make_user("d", oidc_issuer="https://idp", oidc_subject="1"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_job_dedupe_unique_only_while_open(db: Session) -> None:
    db.add(Job(type="t", dedupe_key="k", state="done"))
    db.add(Job(type="t", dedupe_key="k", state="queued"))
    db.flush()
    db.add(Job(type="t", dedupe_key="k", state="queued"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_job_state_check(db: Session) -> None:
    db.add(Job(type="t", state="paused"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_ids_are_uuid7_and_times_are_aware(db: Session) -> None:
    job = Job(type="t")
    db.add(job)
    db.commit()
    db.refresh(job)
    assert job.id.version == 7
    assert job.created_at.tzinfo is not None
    assert job.run_after.tzinfo is not None


def test_ready(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_creates_the_tmp_dir_and_leaves_it_empty(
    client: TestClient, settings: Settings
) -> None:
    assert client.get("/health/ready").status_code == 200
    assert list((settings.data_dir / "tmp").iterdir()) == []


def test_ready_needs_a_writable_data_dir(client: TestClient, settings: Settings) -> None:
    (settings.data_dir / "tmp").mkdir()
    (settings.data_dir / "tmp").chmod(0o555)
    try:
        response = client.get("/health/ready")
    finally:
        (settings.data_dir / "tmp").chmod(0o755)
    assert response.status_code == 503
    assert response.json() == {"detail": "data directory not writable"}


def test_ready_unmigrated(settings: Settings, tmp_path: Path) -> None:
    empty = settings.model_copy(update={"database_url": f"sqlite:///{tmp_path}/empty.db"})
    response = TestClient(create_app(empty)).get("/health/ready")
    assert response.status_code == 503


def test_make_engine_sqlite_pragmas(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path}/p.db")
    with engine.connect() as conn:
        pragmas = {
            name: conn.exec_driver_sql(f"PRAGMA {name}").scalar_one()
            for name in ("journal_mode", "foreign_keys", "busy_timeout")
        }
    assert pragmas == {"journal_mode": "wal", "foreign_keys": 1, "busy_timeout": 30000}


def test_cli_migrate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/cli.db"
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        assert main(["migrate"]) == 0
    finally:
        get_settings.cache_clear()
    assert check_migrations(make_engine(url)) is True
