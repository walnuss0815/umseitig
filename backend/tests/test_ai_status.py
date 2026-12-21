import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.modelhelpers import FakeModel, add_reader
from umseitig.ai import client, status
from umseitig.jobs.queue import Priority, enqueue

URL = "/api/v1/ai/status"


def event(**fields: object) -> str:
    return f"event: message\ndata: {json.dumps({'model': 'm'} | fields)}\n\n"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(client, "TRANSPORT", fake.transport)
    return fake


@pytest.fixture(autouse=True)
def _fresh_status() -> None:
    status.CACHE.clear()


@pytest.fixture
def editor(login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def reader_state(editor: TestClient, slot: str = "reader_1") -> dict[str, object]:
    readers = editor.get(URL).json()["readers"]
    state: dict[str, object] = next(r for r in readers if r["slot"] == slot)
    return state


def test_ready_reader(editor: TestClient, db: Session, fake: FakeModel) -> None:
    add_reader(db)
    state = reader_state(editor)
    assert state["state"] == "ready"
    assert state["reachable"] is True
    assert state["waiting"] is False
    assert state["progress"] is None


def test_unconfigured_slot_is_listed(editor: TestClient, fake: FakeModel) -> None:
    assert reader_state(editor, "reader_2")["state"] == "off"


def test_offline_reader_waits_with_its_next_try(
    editor: TestClient, db: Session, fake: FakeModel
) -> None:
    soon = datetime.now(UTC) + timedelta(minutes=3)
    add_reader(db, next_try_at=soon, failures=2, last_error="connection refused")
    fake.online = False
    state = reader_state(editor)
    assert state["state"] == "unreachable"
    assert state["reachable"] is False
    assert state["waiting"] is True
    assert "last_error" not in state and "next_try_at" not in state  # for admins only


def test_admins_see_the_error_and_the_next_try(
    login_as: Callable[[str], TestClient], db: Session, fake: FakeModel
) -> None:
    soon = datetime.now(UTC) + timedelta(minutes=3)
    add_reader(db, next_try_at=soon, failures=2, last_error="connection refused")
    fake.online = False
    state = reader_state(login_as("admin"))
    assert state["last_error"] == "connection refused"
    assert datetime.fromisoformat(str(state["next_try_at"])) == soon


def test_the_status_probes_connect_for_two_seconds_at_most(
    editor: TestClient, db: Session, fake: FakeModel
) -> None:
    add_reader(db)
    fake.health_status = 404  # health, then the model list
    reader_state(editor)
    assert fake.paths == ["/health", "/v1/models"]
    assert [t["connect"] for t in fake.timeouts] == [2.0, 2.0]
    fake.health_status = 503
    fake.events = event(event="model_status", data={"status": "loaded"})
    status.CACHE.clear()
    fake.timeouts.clear()
    reader_state(editor)
    assert [t["connect"] for t in fake.timeouts] == [2.0, 2.0]  # health, then the event stream


def test_loading_reader_shows_its_progress(
    editor: TestClient, db: Session, fake: FakeModel
) -> None:
    add_reader(db)
    fake.health_status = 503
    fake.events = event(
        event="model_status",
        data={"status": "loading", "progress": {"stages": ["text_model"], "value": 0.5}},
    )
    state = reader_state(editor)
    assert (state["state"], state["progress"], state["reachable"]) == ("loading", 0.5, True)


def test_downloading_reader_shows_the_share_of_all_files(
    editor: TestClient, db: Session, fake: FakeModel
) -> None:
    add_reader(db)
    fake.health_status = 503
    fake.events = event(
        event="download_progress",
        data={
            "https://a/model.gguf": {"done": 30, "total": 100},
            "https://a/m.gguf": {"done": 20, "total": 100},
        },
    )
    state = reader_state(editor)
    assert (state["state"], state["progress"]) == ("downloading", 0.25)


def test_server_without_events_is_just_loading(
    editor: TestClient, db: Session, fake: FakeModel
) -> None:
    add_reader(db)
    fake.health_status = 503
    state = reader_state(editor)
    assert (state["state"], state["progress"]) == ("loading", None)


def test_server_without_health_route_is_asked_for_its_models(
    editor: TestClient, db: Session, fake: FakeModel
) -> None:
    add_reader(db)
    fake.health_status = 404
    assert reader_state(editor)["state"] == "ready"


def test_queue_counts_only_model_jobs(editor: TestClient, db: Session, fake: FakeModel) -> None:
    for type_ in ("ai.read_back", "ai.read_front", "previews.render"):
        enqueue(db, type_, {}, priority=Priority.AI)
    db.commit()
    assert editor.get(URL).json()["queue"] == {"queued": 2, "running": 0, "failed": 0}


def test_status_is_for_editors(login_as: Callable[[str], TestClient], fake: FakeModel) -> None:
    assert login_as("viewer").get(URL).status_code == 403


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (event(event="model_status", data={"status": "loaded"}), ("ready", None)),
        (event(event="model_status", data={"status": "unloaded"}), ("failed", None)),
        (event(event="model_status", data={"status": "sleeping"}), ("ready", None)),
        (event(event="model_remove"), ("loading", None)),
        ("data: not json\n\n", ("loading", None)),
        (
            ": comment\n\n" + event(event="model_status", data={"status": "loading"}),
            ("loading", None),
        ),
        (
            event(event="download_progress", data={"u": {"done": 0, "total": 0}}),
            ("downloading", None),
        ),
        ("", ("loading", None)),
    ],
)
def test_parse_event(text: str, expected: tuple[str, float | None]) -> None:
    assert status.parse_event(text) == expected


def test_the_state_of_a_server_is_remembered_for_a_few_seconds(
    editor: TestClient, db: Session, fake: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_reader(db)
    now = [1000.0]
    monkeypatch.setattr(status, "clock", lambda: now[0])
    assert reader_state(editor)["state"] == "ready"
    asked = fake.attempts
    fake.online = False
    now[0] += status.CACHE_SECONDS - 1
    assert reader_state(editor)["state"] == "ready"
    assert fake.attempts == asked
    now[0] += 2
    assert reader_state(editor)["state"] == "unreachable"
    assert fake.attempts > asked
