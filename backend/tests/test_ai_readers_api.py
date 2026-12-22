import socket
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.orm import Session

from tests.modelhelpers import MODEL, URL, VISION_ANSWER, FakeModel, add_photo, add_reader
from umseitig.ai import client, readers_config
from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.models import AiReader, Job, LoginSession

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


def test_the_configured_reader_sends_the_configured_key(
    admin: TestClient, fake: FakeModel, settings: Settings
) -> None:
    config = {"model_url": URL, "model_name": MODEL, "model_api_key": SecretStr("sekret")}
    admin.app.state.settings = settings.model_copy(update=config)  # type: ignore[attr-defined]
    out = admin.get(f"{BASE}/reader_1").json()
    assert out["from_config"] is True
    assert out["has_key"] is True
    assert fake.keys[-1] == "Bearer sekret"
    # saved in the app, the reader keeps the key without the variable
    admin.put(f"{BASE}/reader_1", json={"enabled": False})
    admin.app.state.settings = settings.model_copy(  # type: ignore[attr-defined]
        update={"model_url": URL, "model_name": MODEL}
    )
    admin.get(f"{BASE}/reader_1")
    assert fake.keys[-1] == "Bearer sekret"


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
        ("http://[2001:db8::1]/v1", False),
        ("http://100.64.0.1/v1", False),
        ("http://0.0.0.0:8080/v1", False),
        ("http://[::ffff:10.0.0.1]/v1", False),
        ("http://[::ffff:8.8.8.8]/v1", True),
        ("http://[2606:4700::1111]/v1", True),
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


def test_the_confirmation_holds_only_for_the_server_it_was_given_for(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    first = BODY | {"url": "https://api.example.com/v1", "external_confirmed": True}
    assert admin.put(f"{BASE}/reader_1", json=first).status_code == 200
    again = admin.put(f"{BASE}/reader_1", json={"model": MODEL})  # same server: kept
    assert again.status_code == 200
    assert again.json()["external_confirmed"] is True

    elsewhere = admin.put(f"{BASE}/reader_1", json={"url": "https://other.example.org/v1"})
    assert elsewhere.status_code == 422
    assert elsewhere.json()["detail"] == "external_confirmation_required"
    assert row(db).url == "https://api.example.com/v1"  # type: ignore[union-attr]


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


def library_jobs(db: Session) -> int:
    db.expire_all()
    return db.query(Job).filter(Job.type == "readings.enqueue_all").count()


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
    assert jobs(db) == 0  # the request queues one job; the job queues the readings
    assert library_jobs(db) == 1
    assert admin.put(f"{BASE}/reader_1", json={"enabled": True}).status_code == 200
    assert library_jobs(db) == 1


def test_a_name_is_resolved_and_external_when_any_address_is_global(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = {
        "models": ["10.0.0.4"],
        "disguised": ["10.0.0.4", "93.184.216.34"],
        "gpu.local": ["8.8.8.8"],
        "api.example.com": ["192.168.1.9"],
        "unresolvable.example.com": None,
        "unresolvable": None,
    }
    monkeypatch.setattr(readers_config, "resolve_host", lambda host: answers[host])
    checks = {name: readers_config.is_external(f"http://{name}:1/v1") for name in answers}
    assert checks == {
        "models": False,
        "disguised": True,
        "gpu.local": True,
        "api.example.com": False,
        "unresolvable.example.com": True,  # as the name looks
        "unresolvable": False,
    }


def test_resolving_gives_up_after_the_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: release.wait(5) and [])
    started = time.monotonic()
    assert readers_config.getaddrinfo_host("slow.example.com", timeout=0.2) is None
    assert time.monotonic() - started < 2
    release.set()
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_: [(2, 1, 6, "", ("10.1.2.3", 0)), (10, 1, 6, "", ("::1", 0, 0, 0))],
    )
    assert readers_config.getaddrinfo_host("x", timeout=1) == ["10.1.2.3", "::1"]


@pytest.mark.parametrize(
    "address",
    [
        "http://user:pass@models:8080/v1",
        "http://user@models:8080/v1",
        "http://models:8080/v1?token=x",
        "http://models:8080/v1#x",
    ],
)
def test_address_with_userinfo_query_or_fragment_is_refused(
    admin: TestClient, db: Session, fake: FakeModel, address: str
) -> None:
    response = admin.put(f"{BASE}/reader_1", json=BODY | {"url": address})
    assert (response.status_code, response.json()["detail"]) == (422, "invalid_url")
    assert row(db) is None


@pytest.mark.parametrize(
    "owned_by_or_id",
    [
        "gpt-4o",
        "claude-3",
        "grok-2",
        "azure-gpt",
        "bedrock-x",
        "vertex-ai",
        "cerebras-llama",
        "sambanova-x",
        "deepinfra-x",
        "nvidia-nim",
    ],
)
def test_more_cloud_words(owned_by_or_id: str) -> None:
    assert readers_config.cloud_models([{"id": owned_by_or_id}]) == [owned_by_or_id]
    assert readers_config.cloud_models([{"id": "x", "owned_by": owned_by_or_id}]) == ["x"]
    assert readers_config.cloud_models([{"id": "gemma-4-e4b", "owned_by": "llamacpp"}]) == []


@pytest.mark.parametrize(
    ("new", "dropped"),
    [
        ("http://other:8080/v1", True),
        ("http://models:9090/v1", True),
        ("https://models:8080/v1", True),
        ("http://MODELS:8080/v1/", False),
        ("http://models:8080/other/v1", False),
    ],
)
def test_a_new_server_does_not_get_the_old_key(
    admin: TestClient, db: Session, fake: FakeModel, new: str, dropped: bool
) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY | {"api_key": "sekret"})
    response = admin.put(f"{BASE}/reader_1", json={"url": new, "external_confirmed": True})
    assert response.status_code == 200, response.text
    assert response.json()["has_key"] is not dropped
    assert (row(db).secret is None) is dropped  # type: ignore[union-attr]
    assert fake.keys[-1] == (None if dropped else "Bearer sekret")


def test_a_new_server_with_a_key_sent_again_keeps_it(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY | {"api_key": "sekret"})
    body = {"url": "http://other:8080/v1", "api_key": "new"}
    assert admin.put(f"{BASE}/reader_1", json=body).json()["has_key"] is True
    assert fake.keys[-1] == "Bearer new"


def test_vision_check_has_its_own_long_timeout(
    admin: TestClient, fake: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY)
    seen: list[float] = []
    real = client._http

    def spy(url: str, key: str | None, read_timeout: float) -> Any:
        seen.append(read_timeout)
        return real(url, key, read_timeout)

    monkeypatch.setattr(client, "_http", spy)
    fake.answers = [VISION_ANSWER]
    admin.post(f"{BASE}/reader_1/vision-check")
    assert seen == [150]


def test_vision_check_holds_no_database_connection_while_it_waits(
    admin: TestClient, fake: FakeModel
) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY)
    busy: list[int] = []
    fake.on_chat = lambda: busy.append(admin.app.state.engine.pool.checkedout())  # type: ignore[attr-defined]
    fake.answers = [VISION_ANSWER]
    assert admin.post(f"{BASE}/reader_1/vision-check").json()["ok"] is True
    assert busy == [0]


@pytest.mark.parametrize("change", ["model", "url", "key"])
def test_a_check_for_an_old_setting_is_not_stored(
    admin: TestClient, db: Session, fake: FakeModel, change: str
) -> None:
    fake.models += [{"id": "other", "object": "model", "owned_by": "llamacpp"}]
    admin.put(f"{BASE}/reader_1", json=BODY)

    def meanwhile() -> None:
        body = {"model": "other"} if change == "model" else {}
        body |= {"url": "http://elsewhere:8080/v1"} if change == "url" else {}
        body |= {"api_key": "new"} if change == "key" else {}
        assert admin.put(f"{BASE}/reader_1", json=body).status_code == 200

    fake.on_chat = meanwhile
    fake.answers = [VISION_ANSWER]
    result = admin.post(f"{BASE}/reader_1/vision-check").json()
    assert result["ok"] is True
    assert result["stored"] is False
    assert row(db).vision_ok_at is None  # type: ignore[union-attr]


def test_a_check_for_the_current_setting_is_stored(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY)
    fake.answers = [VISION_ANSWER]
    assert admin.post(f"{BASE}/reader_1/vision-check").json()["stored"] is True
    assert row(db).vision_ok_at is not None  # type: ignore[union-attr]


def test_vision_check_of_the_configured_reader_stores_it(
    admin: TestClient, db: Session, fake: FakeModel, settings: Settings
) -> None:
    admin.app.state.settings = settings.model_copy(  # type: ignore[attr-defined]
        update={"model_url": URL, "model_name": MODEL}
    )
    fake.answers = [VISION_ANSWER]
    assert admin.post(f"{BASE}/reader_1/vision-check").json()["stored"] is True
    stored = row(db)
    assert stored is not None and stored.from_config and stored.vision_ok_at is not None


def test_vision_check_keeps_the_login_renewal(
    admin: TestClient, db: Session, fake: FakeModel
) -> None:
    admin.put(f"{BASE}/reader_1", json=BODY)
    old = datetime.now(UTC) - timedelta(hours=1)
    db.execute(update(LoginSession).values(last_used_at=old))
    db.commit()
    fake.answers = [VISION_ANSWER]
    assert admin.post(f"{BASE}/reader_1/vision-check").status_code == 200
    db.expire_all()
    assert db.query(LoginSession).one().last_used_at > old + timedelta(minutes=30)
