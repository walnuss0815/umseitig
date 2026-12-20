import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from umseitig.app import create_app
from umseitig.config import Settings
from umseitig.jobs import heartbeat
from umseitig.models import (
    Album,
    ExportItem,
    ExportRun,
    ExportTarget,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    Tag,
    User,
)

Samples = dict[tuple[str, tuple[tuple[str, str], ...]], float]
SECRETS = [
    "CAPTION-SECRET",
    "BACKTEXT-SECRET",
    "BACKNAMES-SECRET",
    "DESCRIPTION-SECRET",
    "PLACE-SECRET",
    "ALBUM-SECRET",
    "TAG-SECRET",
    "FILENAME-SECRET",
    "TARGET-SECRET",
    "ERROR-SECRET",
    "PAYLOAD-SECRET",
    "ODD-SECRET-TYPE",
    "quentin-secret",
    "Quentin Secret",
    "quentin@secret.example",
]


TOKEN = "test-metrics-token"  # noqa: S105
BEARER = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _token(settings: Settings) -> None:
    settings.metrics_token = SecretStr(TOKEN)


def scrape(client: TestClient, headers: dict[str, str] | None = None) -> str:
    response = client.get("/metrics", headers=headers or BEARER)
    assert response.status_code == 200
    return response.text


def parse(text: str) -> Samples:
    return {
        (s.name, tuple(sorted(s.labels.items()))): s.value
        for family in text_string_to_metric_families(text)
        for s in family.samples
    }


def value(samples: Samples, name: str, **labels: str) -> float:
    return samples[(name, tuple(sorted(labels.items())))]


def seed(db: Session, tmp_path: Path) -> list[Photo]:
    user = User(
        username="quentin-secret",
        display_name="Quentin Secret",
        email="quentin@secret.example",
        role="admin",
        language="en",
    )
    album = Album(name="ALBUM-SECRET", description="DESCRIPTION-SECRET", place_name="PLACE-SECRET")
    tag = Tag(name="TAG-SECRET", name_key="tag-secret")
    db.add_all([user, album, tag])
    db.flush()
    now = datetime.now(UTC)
    photos = [
        Photo(
            visible=True,
            caption="CAPTION-SECRET",
            back_text="BACKTEXT-SECRET",
            back_names="BACKNAMES-SECRET",
            own_description="DESCRIPTION-SECRET",
            place_name="PLACE-SECRET",
        ),
        Photo(visible=False, caption="CAPTION-SECRET"),
        Photo(visible=True, caption="CAPTION-SECRET", deleted_at=now, deleted_by=user.id),
    ]
    db.add_all(photos)
    db.flush()
    db.add(PhotoTag(photo_id=photos[0].id, tag_id=tag.id))
    file = SourceFile(
        channel="upload",
        original_name="FILENAME-SECRET.jpg",
        source_path=str(tmp_path / "FILENAME-SECRET.jpg"),
        state="imported",
        error="ERROR-SECRET",
    )
    db.add(file)
    db.flush()
    sides = [
        (photos[0].id, "front"),
        (photos[0].id, "back"),
        (photos[1].id, "front"),
        (photos[2].id, "front"),
        (None, "pending"),
    ]
    for index, (photo_id, kind) in enumerate(sides):
        db.add(
            PhotoSide(
                source_file_id=file.id,
                page_index=index,
                photo_id=photo_id,
                kind=kind,
                width=1,
                height=1,
            )
        )
    db.add(
        PhotoSide(
            source_file_id=file.id,
            page_index=9,
            photo_id=photos[1].id,
            kind="back",
            width=1,
            height=1,
            discarded_at=now,
        )
    )
    db.add_all(
        [
            ImportSession(
                user_id=user.id,
                album_id=album.id,
                kind="upload",
                pairing_mode="two_page",
                expects_envelope=False,
                state=state,
            )
            for state in ("active", "closed", "closed")
        ]
    )
    db.add_all(
        [
            Job(
                type="import.file",
                payload={"x": "PAYLOAD-SECRET"},
                run_after=now - timedelta(seconds=100),
            ),
            Job(type="import.file", payload={}),
            Job(type="import.file", state="running", error="ERROR-SECRET"),
            Job(type="previews.render", state="done"),
            Job(type="previews.render", run_after=now + timedelta(hours=1)),
            Job(type="ODD-SECRET-TYPE"),
            Job(type="ODD-SECRET-TYPE-2", state="running"),
        ]
    )
    target = ExportTarget(name="TARGET-SECRET", type="folder", settings={})
    db.add(target)
    db.flush()
    run = ExportRun(target_id=target.id, template="{caption}", content_language="en")
    db.add(run)
    db.flush()
    for state in ("waiting", "waiting", "failed"):
        db.add(
            ExportItem(
                run_id=run.id,
                photo_id=uuid.uuid4(),
                photo_version=1,
                state=state,
                album_name="ALBUM-SECRET",
                file_name="FILENAME-SECRET.jpg",
                error="ERROR-SECRET",
            )
        )
    db.commit()
    return photos


def test_prometheus_text_format(client: TestClient) -> None:
    response = client.get("/metrics", headers=BEARER)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE umseitig_photos gauge" in response.text


def test_counts_from_the_database(client: TestClient, db: Session, tmp_path: Path) -> None:
    seed(db, tmp_path)
    s = parse(scrape(client))
    assert value(s, "umseitig_database_up") == 1
    assert value(s, "umseitig_jobs", type="import.file", state="queued") == 2
    assert value(s, "umseitig_jobs", type="import.file", state="running") == 1
    assert value(s, "umseitig_jobs", type="import.file", state="done") == 0
    assert value(s, "umseitig_jobs", type="previews.render", state="done") == 1
    assert value(s, "umseitig_jobs", type="previews.render", state="queued") == 1
    # types the code does not register (they could be anything) share one label
    assert value(s, "umseitig_jobs", type="other", state="queued") == 1
    assert value(s, "umseitig_jobs", type="other", state="running") == 1
    # only jobs that are due count, and the age runs from the time they became due
    assert value(s, "umseitig_job_oldest_queued_age_seconds") == pytest.approx(100, abs=30)
    assert value(s, "umseitig_photos", state="total") == 3
    assert value(s, "umseitig_photos", state="visible") == 1
    assert value(s, "umseitig_photos", state="trashed") == 1
    assert value(s, "umseitig_photo_sides", kind="front") == 3
    assert value(s, "umseitig_photo_sides", kind="back") == 1
    assert value(s, "umseitig_photo_sides", kind="pending") == 1
    assert value(s, "umseitig_photo_sides", kind="envelope") == 0
    assert value(s, "umseitig_import_sessions", state="active") == 1
    assert value(s, "umseitig_import_sessions", state="closed") == 2
    assert value(s, "umseitig_import_sessions", state="checking") == 0
    assert value(s, "umseitig_export_items", state="waiting") == 2
    assert value(s, "umseitig_export_items", state="failed") == 1
    assert value(s, "umseitig_export_items", state="done") == 0


def test_empty_database(client: TestClient) -> None:
    text = scrape(client)
    assert [line for line in text.splitlines() if line.startswith("umseitig_database_up")] == [
        "umseitig_database_up 1.0"
    ]
    s = parse(text)
    assert value(s, "umseitig_job_oldest_queued_age_seconds") == 0
    assert value(s, "umseitig_photos", state="total") == 0
    assert not [name for name, _ in s if name == "umseitig_jobs"]


def test_worker_heartbeat_age(client: TestClient, engine: Engine) -> None:
    assert "umseitig_worker_heartbeat_age_seconds" not in scrape(client)
    heartbeat.beat(engine, "host:1", datetime.now(UTC) - timedelta(seconds=40))
    heartbeat.beat(engine, "host:2", datetime.now(UTC) - timedelta(seconds=90))
    s = parse(scrape(client))
    # the freshest worker counts
    assert value(s, "umseitig_worker_heartbeat_age_seconds") == pytest.approx(40, abs=10)


def test_database_down_is_reported_not_raised(settings: Settings, tmp_path: Path) -> None:
    empty = settings.model_copy(update={"database_url": f"sqlite:///{tmp_path}/empty.db"})
    text = scrape(TestClient(create_app(empty)))
    assert value(parse(text), "umseitig_database_up") == 0
    assert [line for line in text.splitlines() if line.startswith("umseitig_database_up")] == [
        "umseitig_database_up 0.0"
    ]


def test_request_metrics_use_the_route_template(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, tmp_path: Path
) -> None:
    photo = seed(db, tmp_path)[0]
    login_as("viewer")
    assert client.get(f"/api/v1/photos/{photo.id}").status_code == 200
    assert client.get(f"/api/v1/photos/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/v1/does-not-exist-SECRET-PATH").status_code == 404
    text = scrape(client)
    s = parse(text)
    templates = {
        dict(labels)["route"]
        for name, labels in s
        if name == "umseitig_http_requests_total" and dict(labels)["route"].startswith("/api/v1/p")
    }
    assert len(templates) == 1
    template = templates.pop()
    assert template.startswith("/api/v1/photos/{") and template.endswith("}")
    labels = {"method": "GET", "route": template}
    assert value(s, "umseitig_http_requests_total", **labels, status="2xx") == 1
    assert value(s, "umseitig_http_requests_total", **labels, status="4xx") == 1
    assert value(s, "umseitig_http_requests_total", method="GET", route="other", status="4xx") >= 1
    assert value(s, "umseitig_http_request_duration_seconds_count", **labels, status="2xx") == 1
    assert str(photo.id) not in text
    assert "SECRET-PATH" not in text


def test_unknown_methods_share_one_label(client: TestClient) -> None:
    client.request("BREW", "/health/live")
    client.request("PURR", "/health/live")
    s = parse(scrape(client))
    methods = {
        dict(labels)["method"] for name, labels in s if name == "umseitig_http_requests_total"
    }
    assert methods == {"other"}


def test_no_personal_data(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, tmp_path: Path
) -> None:
    photos = seed(db, tmp_path)
    login_as("viewer")
    client.get(f"/api/v1/photos/{photos[0].id}")
    client.get("/api/v1/albums")
    client.get("/api/v1/tags")
    text = scrape(client)
    leaked = [secret for secret in SECRETS if secret in text]
    assert leaked == []
    assert not any(str(p.id) in text for p in photos)
    assert "viewer" not in text


def test_token_protects_metrics(client: TestClient) -> None:
    anonymous = client.get("/metrics")
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == "Bearer"
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/metrics", headers={"Authorization": TOKEN}).status_code == 401
    assert client.get("/metrics", params={"token": TOKEN}).status_code == 401
    scrape(client, BEARER)


@pytest.mark.parametrize("token", [None, SecretStr("")])
def test_metrics_are_disabled_without_a_token(
    client: TestClient, settings: Settings, token: SecretStr | None
) -> None:
    settings.metrics_token = token
    for headers in ({}, BEARER, {"Authorization": "Bearer "}):
        response = client.get("/metrics", headers=headers)
        assert response.status_code == 404
        assert "umseitig" not in response.text


def test_token_file_variant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = tmp_path / "token"
    secret.write_text("from-file\n")
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "t" * 32)
    monkeypatch.setenv("UMSEITIG_METRICS_TOKEN_FILE", str(secret))
    assert Settings().metrics_token == SecretStr("from-file")


def test_metrics_paths_are_not_served_by_the_spa(tmp_path: Path, settings: Settings) -> None:
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>spa</html>")
    settings.static_dir = static
    client = TestClient(create_app(settings))
    assert "spa" not in client.get("/metrics").text
    assert client.get("/metrics/x").status_code == 404
    assert client.get("/metrics/x").headers["content-type"].startswith("application/json")
    # only the exact name and the folder are reserved: a client route may start with the letters
    assert "spa" in client.get("/metricsfoo").text
