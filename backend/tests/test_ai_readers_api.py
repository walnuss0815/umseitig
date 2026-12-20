from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.modelhelpers import MODEL, URL, VISION_ANSWER, FakeModel, add_photo, add_reader
from umseitig.ai import client, readers_config
from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.models import AiReader, Job

BASE = "/api/v1/ai/readers"
BODY = {"url": URL, "model": MODEL}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(client, "TRANSPORT", fake.transport)
    return fake


@pytest.fixture
def admin(login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("admin")


def row(db: Session, slot: str = "reader_1") -> AiReader | None:
    db.expire_all()
    return db.query(AiReader).filter_by(slot=slot).one_or_none()


def test_unconfigured_slot(admin: TestClient, fake: FakeModel) -> None:
    body = admin.get(f"{BASE}/reader_2").json()
    assert body["configured"] is False
    assert body["enabled"] is False
    assert body["models"] is None


def test_unknown_slot(admin: TestClient, fake: FakeModel) -> None:
    assert admin.get(f"{BASE}/reader_3").status_code == 422


def test_save_lists_models_and_stores_the_reader(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    fake.models += [{"id": "other", "object": "model", "owned_by": "llamacpp"}]
    response = admin.put(f"{BASE}/reader_1", json=BODY | {"api_key": "sekret"})
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["models"] == [MODEL, "other"]
    assert out["cloud_models"] == []
    assert out["has_key"] is True
    assert out["enabled"] is False
    assert out["external"] is False
    assert "sekret" not in response.text
    stored = row(db)
    assert stored is not None
    assert stored.secret is not None and b"sekret" not in stored.secret
    assert fake.keys[-1] == "Bearer sekret"
    # the key is write-only: a read does not show it, and a save without one keeps it
    assert "sekret" not in admin.get(f"{BASE}/reader_1").text
    admin.put(f"{BASE}/reader_1", json={"model": "other"})
    db.expire_all()
    kept = row(db)
    assert kept is not None and kept.secret is not None
    assert secrets.decrypt(Settings(secret_key="t" * 32), kept.secret) == "sekret"
    admin.put(f"{BASE}/reader_1", json={"api_key": ""})
    assert row(db).secret is None  # type: ignore[union-attr]


def test_model_id_must_be_offered_exactly(admin: TestClient, db: Session, fake: FakeModel) -> None:
    for wrong in ("gemma-4-e4b", "gemma-4-E4B ", "gemma"):
        response = admin.put(f"{BASE}/reader_1", json=BODY | {"model": wrong})
        assert response.status_code == 422
        assert response.json()["detail"] == "model_not_offered"
        assert response.json()["models"] == [MODEL]
    assert row(db) is None


def test_unreachable_server_cannot_be_saved(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    fake.online = False
    response = admin.put(f"{BASE}/reader_1", json=BODY)
    assert response.status_code == 502
    assert response.json()["detail"] == "server_unreachable"
    assert row(db) is None


def test_a_new_reader_needs_address_and_model(admin: TestClient, fake: FakeModel) -> None:
    assert admin.put(f"{BASE}/reader_1", json={"enabled": False}).status_code == 422
    assert (
        admin.put(f"{BASE}/reader_1", json={"url": "ftp://x/v1", "model": "m"}).status_code == 422
    )


def test_cloud_models_are_warned_about(admin: TestClient, fake: FakeModel) -> None:
    fake.models += [
        {"id": "kimi-k2", "object": "model", "owned_by": "groq"},
        {"id": "deepseek-chat", "object": "model", "owned_by": "local"},
        {"id": "plain", "object": "model", "owned_by": "me"},
    ]
    out = admin.put(f"{BASE}/reader_1", json=BODY).json()
    assert out["cloud_models"] == ["kimi-k2", "deepseek-chat"]
    assert out["models"] == [MODEL, "kimi-k2", "deepseek-chat", "plain"]


@pytest.mark.parametrize(
    ("address", "external"),
    [
        ("http://localhost:8080/v1", False),
        ("http://127.0.0.1:8080/v1", False),
        ("http://[::1]:8080/v1", False),
        ("http://10.1.2.3:8080/v1", False),
        ("http://172.16.0.9/v1", False),
        ("http://192.168.1.5:1234/v1", False),
        ("http://[fd12:3456::1]/v1", False),
        ("http://gpu.local:8080/v1", False),
        ("http://models:8080/v1", False),
        ("https://api.example.com/v1", True),
        ("http://8.8.8.8/v1", True),
        ("http://172.32.0.1/v1", True),
        ("http://[2001:db8::1]/v1", True),
    ],
)
def test_private_addresses(address: str, external: bool) -> None:
    assert readers_config.is_external(address) is external


def test_external_address_needs_confirmation(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    body = BODY | {"url": "https://api.example.com/v1"}
    refused = admin.put(f"{BASE}/reader_1", json=body)
    assert refused.status_code == 422
    assert refused.json()["detail"] == "external_confirmation_required"
    assert row(db) is None
    accepted = admin.put(f"{BASE}/reader_1", json=body | {"external_confirmed": True})
    assert accepted.status_code == 200
    assert accepted.json()["external"] is True
    assert accepted.json()["external_confirmed"] is True


def test_enabling_needs_a_passed_vision_check(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    refused = admin.put(f"{BASE}/reader_1", json=BODY | {"enabled": True})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "vision_check_required"
    assert row(db) is None
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.answers = [VISION_ANSWER]
    assert admin.post(f"{BASE}/reader_1/vision-check").json()["ok"] is True
    assert admin.put(f"{BASE}/reader_1", json={"enabled": True}).json()["enabled"] is True
    assert row(db).enabled is True  # type: ignore[union-attr]


def test_vision_check_sends_a_typed_word_as_image(admin: TestClient, fake: FakeModel) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.answers = [VISION_ANSWER]
    admin.post(f"{BASE}/reader_1/vision-check")
    (message,) = fake.chats[-1]["messages"]
    assert [part["type"] for part in message["content"]] == ["image_url", "text"]
    assert message["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_failed_vision_check(admin: TestClient, db: Session, fake: FakeModel) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.answers = ["?"]
    result = admin.post(f"{BASE}/reader_1/vision-check")
    assert result.status_code == 200
    assert result.json()["ok"] is False
    assert row(db).vision_ok_at is None  # type: ignore[union-attr]
    assert admin.put(f"{BASE}/reader_1", json={"enabled": True}).status_code == 409


def test_vision_check_of_unknown_or_offline_reader(admin: TestClient, fake: FakeModel) -> None:
    assert admin.post(f"{BASE}/reader_2/vision-check").status_code == 404
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.online = False
    assert admin.post(f"{BASE}/reader_1/vision-check").status_code == 502


def test_a_change_needs_a_new_vision_check(admin: TestClient, db: Session, fake: FakeModel) -> None:
    fake.models += [{"id": "other", "object": "model", "owned_by": "llamacpp"}]
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.answers = [VISION_ANSWER]
    admin.post(f"{BASE}/reader_1/vision-check")
    admin.put(f"{BASE}/reader_1", json={"enabled": True})
    refused = admin.put(f"{BASE}/reader_1", json={"model": "other", "enabled": True})
    assert refused.status_code == 409
    saved = admin.put(f"{BASE}/reader_1", json={"model": "other", "enabled": False})
    assert saved.json()["enabled"] is False
    assert row(db).vision_ok_at is None  # type: ignore[union-attr]


def test_readers_are_read_for_the_admin_only(
    login_as: Callable[[str], TestClient], fake: FakeModel
) -> None:
    assert login_as("editor").get(f"{BASE}/reader_1").status_code == 403


def test_default_reader_comes_from_the_configuration(
    admin: TestClient, db: Session, fake: FakeModel, settings: Settings
) -> None:
    admin.app.state.settings = settings.model_copy(update={"model_url": URL, "model_name": MODEL})  # type: ignore[attr-defined]
    out = admin.get(f"{BASE}/reader_1").json()
    assert (out["url"], out["model"]) == (URL, MODEL)
    assert out["from_config"] is True
    assert out["enabled"] is True
    assert out["configured"] is True
    assert admin.get(f"{BASE}/reader_2").json()["configured"] is False
    # saving it in the app overrides the configuration
    saved = admin.put(f"{BASE}/reader_1", json={"enabled": False}).json()
    assert saved["from_config"] is False
    assert row(db).from_config is False  # type: ignore[union-attr]


def test_a_stored_reader_wins_over_the_configuration(
    admin: TestClient, db: Session, fake: FakeModel, settings: Settings
) -> None:
    add_reader(db, model="mine")
    admin.app.state.settings = settings.model_copy(update={"model_url": URL, "model_name": MODEL})  # type: ignore[attr-defined]
    out = admin.get(f"{BASE}/reader_1").json()
    assert out["model"] == "mine"
    assert out["from_config"] is False


def jobs(db: Session) -> int:
    db.expire_all()
    return db.query(Job).filter(Job.type.like("ai.read_%")).count()


def test_enabling_a_reader_queues_the_library(
    admin: TestClient, db: Session, fake: FakeModel, settings: Settings
) -> None:
    add_photo(db, settings)
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.answers = [VISION_ANSWER]
    admin.post(f"{BASE}/reader_1/vision-check")
    assert jobs(db) == 0
    admin.put(f"{BASE}/reader_1", json={"external_confirmed": False})
    assert jobs(db) == 0
    assert admin.put(f"{BASE}/reader_1", json={"enabled": True}).status_code == 200
    assert jobs(db) == 2
    assert admin.put(f"{BASE}/reader_1", json={"enabled": True}).status_code == 200
    assert jobs(db) == 2
