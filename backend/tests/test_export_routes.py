import datetime as dt
import logging
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.exporthelpers import make_image, read_tags, seed_photo
from umseitig.config import Settings
from umseitig.export import render, routes
from umseitig.export.build import BuiltFile, ExportPlan
from umseitig.export.template import DEFAULT_TEMPLATE
from umseitig.models import Photo
from umseitig.storage.child import DecodeTimeout
from umseitig.streaming import ClosingResponse

LATER = dt.datetime(2026, 5, 1, tzinfo=dt.UTC)


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("viewer")


def assert_builds_free() -> None:
    assert routes.BUILDS.acquire(blocking=False)
    assert routes.BUILDS.acquire(blocking=False)
    routes.BUILDS.release()
    routes.BUILDS.release()


def fake_build(settings: Settings, pause: float = 0) -> Callable[[Settings, ExportPlan], BuiltFile]:
    def build(_: Settings, __: ExportPlan) -> BuiltFile:
        time.sleep(pause)
        path = settings.data_dir / "tmp" / f"fake-{uuid.uuid4()}.jpg"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"jpeg")
        return BuiltFile(path, "", "", 4)

    return build


def tmp_files(settings: Settings) -> list[Path]:
    folder = settings.data_dir / "tmp"
    return list(folder.iterdir()) if folder.exists() else []


def test_download(api: TestClient, db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 6, 14, 12),
        date_precision="day",
        own_description="Über den Wolken",
        tags=("Berge",),
    )
    response = api.get(f"/api/v1/photos/{photo.id}/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="1974-06-14_{photo.id.hex[-8:]}.jpg"'
    )
    assert int(response.headers["content-length"]) == len(response.content)
    assert response.headers["cache-control"] == "private, no-store"
    final = tmp_path / "final.jpg"
    final.write_bytes(response.content)
    tags = read_tags(final)
    assert tags["ExifIFD:DateTimeOriginal"] == "1974:06:14 12:00:00"
    assert tags["IFD0:ImageDescription"] == "Über den Wolken"
    assert tags["XMP-digiKam:TagsList"] == "Berge"
    assert tmp_files(settings) == []


def test_download_name_without_date(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    response = api.get(f"/api/v1/photos/{photo.id}/export")
    assert f'filename="undated_{photo.id.hex[-8:]}.jpg"' in response.headers["content-disposition"]


@pytest.mark.parametrize("role", ["viewer", "editor", "admin"])
@pytest.mark.parametrize("state", ["hidden", "deleted", "missing"])
def test_download_only_visible_photos(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    tmp_path: Path,
    role: str,
    state: str,
) -> None:
    fields: dict[str, Any] = {
        "hidden": {"visible": False},
        "deleted": {"deleted_at": LATER},
        "missing": {},
    }
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    for key, value in fields[state].items():
        setattr(photo, key, value)
    db.commit()
    api = login_as(role)
    target = photo.id if state != "missing" else uuid.uuid4()
    response = api.get(f"/api/v1/photos/{target}/export")
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


def test_download_reports_a_missing_original(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    for path in (settings.data_dir / "originals").rglob("*.jpg"):
        path.chmod(0o644)
        path.unlink()
    response = api.get(f"/api/v1/photos/{photo.id}/export")
    assert response.status_code == 409
    assert response.json() == {"detail": "source_missing"}
    assert tmp_files(settings) == []
    assert_builds_free()


def test_every_failed_build_is_logged(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    url = f"/api/v1/photos/{photo.id}/export"
    settings.exiftool = "no-such-exiftool-binary"
    with caplog.at_level(logging.WARNING, logger=routes.__name__):
        assert api.get(url).status_code == 500
    assert f"export {photo.id} failed: exiftool_missing" in caplog.text


def test_a_decode_timeout_asks_to_retry(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), rotation=90)

    def timeout(*_: Any, **__: Any) -> None:
        raise DecodeTimeout("decoding timed out")

    monkeypatch.setattr(render, "run_in_child", timeout)
    response = api.get(f"/api/v1/photos/{photo.id}/export")
    assert response.status_code == 503
    assert response.json() == {"detail": "render_timeout"}
    assert response.headers["retry-after"] == "5"
    assert tmp_files(settings) == []
    assert_builds_free()


def test_download_reports_an_unreadable_original(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), rotation=90)
    for path in (settings.data_dir / "originals").rglob("*.jpg"):
        path.chmod(0o644)
        path.write_bytes(b"not a jpeg")
    response = api.get(f"/api/v1/photos/{photo.id}/export")
    assert response.status_code == 409
    assert response.json() == {"detail": "render_failed"}
    assert tmp_files(settings) == []


def test_download_reports_a_missing_exiftool(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    monkeypatch.setattr(settings, "exiftool", "no-such-exiftool-binary")
    response = api.get(f"/api/v1/photos/{photo.id}/export")
    assert response.status_code == 500
    assert response.json() == {"detail": "exiftool_missing"}


def test_at_most_two_builds_at_once(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    url = f"/api/v1/photos/{photo.id}/export"
    lock = threading.Lock()
    state = {"now": 0, "most": 0}
    build = fake_build(settings, 0.2)

    def counted(_: Settings, plan: ExportPlan) -> BuiltFile:
        with lock:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        try:
            return build(settings, plan)
        finally:
            with lock:
                state["now"] -= 1

    monkeypatch.setattr(routes, "build_planned", counted)
    results: list[int] = []

    def fetch() -> None:
        results.append(api.get(url).status_code)

    threads = [threading.Thread(target=fetch) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [200] * 5
    assert state["most"] == 2
    assert tmp_files(settings) == []


def test_a_busy_server_answers_503(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    assert routes.BUILDS.acquire(blocking=False)
    assert routes.BUILDS.acquire(blocking=False)
    try:
        response = api.get(f"/api/v1/photos/{photo.id}/export")
    finally:
        routes.BUILDS.release()
        routes.BUILDS.release()
    assert response.status_code == 503
    assert response.json() == {"detail": "export_busy"}
    assert response.headers["retry-after"] == "5"
    assert api.get(f"/api/v1/photos/{photo.id}/export").status_code == 200


def test_the_database_is_released_before_building(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    pool = api.app.state.engine.pool  # type: ignore[attr-defined]
    seen: list[int] = []
    build = fake_build(settings)

    def watching(settings: Settings, plan: ExportPlan) -> BuiltFile:
        seen.append(pool.checkedout())
        return build(settings, plan)

    monkeypatch.setattr(routes, "build_planned", watching)
    assert api.get(f"/api/v1/photos/{photo.id}/export").status_code == 200
    assert seen == [0]


def test_the_streamed_file_is_closed_and_leaves_no_temp_file(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    opened: list[Any] = []

    def recording(file: Any, **kwargs: Any) -> ClosingResponse:
        opened.append(file)
        return ClosingResponse(file, **kwargs)

    monkeypatch.setattr(routes, "ClosingResponse", recording)
    assert api.get(f"/api/v1/photos/{photo.id}/export").status_code == 200
    assert opened[0].closed
    assert tmp_files(settings) == []


def preview(api: TestClient, **body: Any) -> Any:
    return api.post("/api/v1/export/template/preview", json=body)


def test_template_preview_uses_the_given_photo(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    tmp_path: Path,
) -> None:
    first = seed_photo(
        db, settings, make_image(tmp_path / "a.jpg"), caption="first", own_description="Opa"
    )
    seed_photo(db, settings, make_image(tmp_path / "b.jpg"), caption="second")
    api = login_as("admin")
    response = preview(api, template="{own_description}\n{caption}", photo_id=str(first.id))
    assert response.status_code == 200
    assert response.json() == {"description": "Opa\nfirst"}


def test_template_preview_defaults_to_the_latest_change(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    tmp_path: Path,
) -> None:
    older = seed_photo(db, settings, make_image(tmp_path / "a.jpg"), caption="older")
    newer = seed_photo(db, settings, make_image(tmp_path / "b.jpg"), caption="newer")
    hidden = seed_photo(db, settings, make_image(tmp_path / "c.jpg"), caption="hidden")
    older.updated_at = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    newer.updated_at = dt.datetime(2026, 2, 1, tzinfo=dt.UTC)
    hidden.updated_at = dt.datetime(2026, 3, 1, tzinfo=dt.UTC)
    hidden.visible = False
    db.commit()
    response = preview(login_as("admin"), template="{caption}")
    assert response.json() == {"description": "newer"}


def test_template_preview_rejects_unknown_placeholders(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    tmp_path: Path,
) -> None:
    seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    response = preview(login_as("admin"), template="{caption} {place}")
    assert response.status_code == 422
    assert response.json() == {"detail": "unknown_placeholder", "placeholders": ["place"]}


def test_template_preview_without_photos(
    client: TestClient, login_as: Callable[[str], TestClient]
) -> None:
    response = preview(login_as("admin"), template="{caption}")
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


def test_template_preview_for_a_hidden_photo(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    tmp_path: Path,
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "a.jpg"))
    photo.visible = False
    db.commit()
    response = preview(login_as("admin"), template="{caption}", photo_id=str(photo.id))
    assert response.status_code == 404


def test_default_template_is_used_when_the_photo_has_everything(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    tmp_path: Path,
) -> None:
    photo: Photo = seed_photo(
        db,
        settings,
        make_image(tmp_path / "a.jpg"),
        date_value=dt.datetime(1974, 1, 1, 12),
        date_precision="year",
        caption="c",
    )
    response = preview(login_as("admin"), template=DEFAULT_TEMPLATE, photo_id=str(photo.id))
    assert response.json() == {"description": "c\nDatum: 1974 (nur Jahr)"}
