import re
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.exporthelpers import MAX, make_image
from tests.modelhelpers import VISION_ANSWER, FakeModel
from umseitig.ai import client
from umseitig.app import create_app
from umseitig.auth.deps import Role, public
from umseitig.config import Settings
from umseitig.models import (
    AiReader,
    Album,
    ChangeLog,
    CustomPlace,
    ExportItem,
    ExportRun,
    ExportTarget,
    ImportSession,
    Photo,
    PhotoSide,
    SourceFile,
    Suggestion,
    Tag,
    User,
)
from umseitig.storage.originals import store_original
from umseitig.storage.previews import preview_relpaths

ROLES = ["viewer", "editor", "admin"]
ROUTE_COUNT = 108  # the three duplicate pair routes are in test_duplicates.py
MODEL_URL = "http://models:8080/v1"
PHOTO_ID = uuid.UUID(int=1)
CHANGE_ID = uuid.UUID(int=2)
BATCH_ID = uuid.UUID(int=3)
TARGET_ID = uuid.UUID(int=4)
SPARE_TARGET_ID = uuid.UUID(int=5)
RUN_ID = uuid.UUID(int=6)
SUGGESTION_ID = uuid.UUID(int=7)
CUSTOM_PLACE_ID = uuid.UUID(int=8)
START_BODY = {"album_name": "A", "pairing_mode": "two_page", "expects_envelope": False}
PASSWORD_BODY = {"current_password": "password123", "new_password": "new-password123"}

ROUTES: list[tuple[str, str, dict[str, Any] | None, str]] = [
    ("POST", "/api/v1/auth/logout", None, "viewer"),
    ("GET", "/api/v1/users/me", None, "viewer"),
    ("PATCH", "/api/v1/users/me", {"display_name": "Me"}, "viewer"),
    ("POST", "/api/v1/users/me/password", PASSWORD_BODY, "viewer"),
    ("GET", "/api/v1/users", None, "admin"),
    (
        "POST",
        "/api/v1/users",
        {"username": "new", "display_name": "New", "role": "viewer", "language": "en"}
        | {"password": "password123"},
        "admin",
    ),
    ("PATCH", "/api/v1/users/{id}", {"display_name": "Changed"}, "admin"),
    ("POST", "/api/v1/users/{id}/password", {"new_password": "new-password123"}, "admin"),
    ("POST", "/api/v1/sessions", START_BODY, "editor"),
    ("GET", "/api/v1/sessions", None, "editor"),
    ("GET", "/api/v1/sessions/{session}", None, "editor"),
    ("GET", "/api/v1/albums", None, "viewer"),
    ("POST", "/api/v1/albums", {"name": "New"}, "editor"),
    ("GET", "/api/v1/albums/{album}", None, "viewer"),
    ("PATCH", "/api/v1/albums/{album}", {"name": "Changed", "version": 1}, "editor"),
    ("POST", "/api/v1/albums/{album}/photos", {"photo_ids": []}, "editor"),
    ("DELETE", "/api/v1/albums/{album}/photos", {"photo_ids": []}, "editor"),
    ("DELETE", "/api/v1/albums/{album}", None, "editor"),
    ("GET", "/api/v1/tags", None, "viewer"),
    ("POST", "/api/v1/tags", {"name": "New"}, "editor"),
    ("PATCH", "/api/v1/tags/{tag}", {"name": "Changed"}, "editor"),
    ("DELETE", "/api/v1/tags/{tag}", None, "editor"),
    ("GET", "/api/v1/import/status", None, "editor"),
    ("GET", "/api/v1/import/check", None, "editor"),
    ("POST", "/api/v1/dates/parse", {"text": "14.6.74"}, "viewer"),
    ("GET", "/api/v1/photos", None, "viewer"),
    ("GET", "/api/v1/photos/{photo}", None, "viewer"),
    ("GET", "/api/v1/photos/{photo}/download", None, "viewer"),
    ("GET", "/api/v1/photos/{photo}/export", None, "viewer"),
    ("GET", "/api/v1/photos/{photo}/export-preview", None, "editor"),
    ("GET", "/api/v1/settings/auth", None, "admin"),
    ("PUT", "/api/v1/settings/auth", {"local_login": True}, "admin"),
    ("DELETE", "/api/v1/settings/auth/warnings/last_admin_kept", None, "admin"),
    ("POST", "/api/v1/export/template/preview", {"template": "{caption}"}, "admin"),
    ("PATCH", "/api/v1/photos/{photo}", {"version": 1, "caption": "c"}, "editor"),
    ("GET", "/api/v1/photos/{photo}/history", None, "editor"),
    ("POST", "/api/v1/photos/{photo}/undo", {"change_id": str(CHANGE_ID)}, "editor"),
    ("POST", "/api/v1/changes/{batch}/undo", None, "editor"),
    (
        "POST",
        "/api/v1/photos/bulk",
        {"items": [{"photo_id": str(PHOTO_ID), "version": 1}], "set": {"add_tags": ["x"]}},
        "editor",
    ),
    ("GET", "/api/v1/duplicates", None, "editor"),
    ("GET", "/api/v1/duplicates/count", None, "editor"),
    ("GET", "/api/v1/trash", None, "editor"),
    ("POST", "/api/v1/trash/restore", {}, "editor"),
    ("POST", "/api/v1/trash/delete", {}, "admin"),
    ("GET", "/api/v1/places?q=Breslau", None, "editor"),
    ("GET", "/api/v1/custom-places", None, "viewer"),
    (
        "POST",
        "/api/v1/custom-places",
        {"name": "Neu", "aliases": [], "latitude": 1.0, "longitude": 2.0},
        "editor",
    ),
    ("PATCH", "/api/v1/custom-places/{custom_place}", {"version": 1, "aliases": ["Alt"]}, "editor"),
    ("DELETE", "/api/v1/custom-places/{custom_place}", None, "editor"),
    ("POST", "/api/v1/custom-places/{custom_place}/aliases", {"alias": "Oma"}, "editor"),
    (
        "POST",
        "/api/v1/custom-places/{custom_place}/apply",
        {"old": {"name": "Haus", "latitude": 1.0, "longitude": 2.0}},
        "editor",
    ),
    ("PATCH", "/api/v1/sides/{side}", {"rotation": 90, "version": 1}, "editor"),
    ("GET", "/api/v1/settings/export", None, "admin"),
    ("PUT", "/api/v1/settings/export", {"content_language": "en"}, "admin"),
    ("GET", "/api/v1/settings/map", None, "viewer"),
    ("PUT", "/api/v1/settings/map", {"enabled": False}, "admin"),
    ("GET", "/api/v1/targets", None, "editor"),
    ("POST", "/api/v1/targets", {"name": "New disk", "type": "folder"}, "admin"),
    ("GET", "/api/v1/targets/{target}", None, "admin"),
    ("PATCH", "/api/v1/targets/{target}", {"enabled": False}, "admin"),
    ("POST", "/api/v1/targets/{target}/check", None, "admin"),
    ("DELETE", "/api/v1/targets/{spare}", None, "admin"),
    ("POST", "/api/v1/exports/preflight", {"photo_ids": [str(PHOTO_ID)]}, "editor"),
    (
        "POST",
        "/api/v1/exports",
        {"target_id": str(TARGET_ID), "photo_ids": [str(PHOTO_ID)]},
        "editor",
    ),
    ("GET", "/api/v1/exports", None, "editor"),
    ("GET", "/api/v1/exports/{run}", None, "editor"),
    ("POST", "/api/v1/exports/{run}/retry", {}, "editor"),
    ("GET", "/api/v1/ai/readers/reader_1", None, "admin"),
    ("PUT", "/api/v1/ai/readers/reader_1", {"url": MODEL_URL, "model": "m"}, "admin"),
    ("POST", "/api/v1/ai/readers/reader_1/vision-check", None, "admin"),
    ("GET", "/api/v1/ai/status", None, "editor"),
    ("POST", "/api/v1/ai/analyse", {"all": True}, "editor"),
    ("GET", "/api/v1/ai/settings", None, "admin"),
    ("PUT", "/api/v1/ai/settings", {"auto_save_dates": False}, "admin"),
    ("GET", "/api/v1/suggestions", None, "editor"),
    ("GET", "/api/v1/suggestions/count", None, "editor"),
    ("POST", "/api/v1/suggestions/{suggestion}/accept", {"version": 1}, "editor"),
    ("POST", "/api/v1/suggestions/{suggestion}/ignore", None, "editor"),
    ("POST", "/api/v1/photos/{photo}/suggestions/accept-all", {"version": 1}, "editor"),
    ("POST", "/api/v1/albums/{album}/period/apply", {"version": 1}, "editor"),
    ("POST", "/api/v1/ai/auto/undo", {"photo_ids": []}, "editor"),
]


@pytest.fixture(autouse=True)
def _model_server(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeModel(("m",))
    fake.answers = [VISION_ANSWER]
    monkeypatch.setattr(client, "TRANSPORT", fake.transport)


def _calls(dependant: Dependant) -> list[Any]:
    found = [dependant.call]
    for sub in dependant.dependencies:
        found += _calls(sub)
    return found


def test_every_route_declares_access(settings: Settings) -> None:
    checked = set()
    offending = []
    for ctx in iter_route_contexts(create_app(settings).routes):
        route = ctx.original_route
        if not isinstance(route, APIRoute):
            continue
        checked.add((tuple(sorted(route.methods or ())), route.path))
        calls = _calls(route.dependant)
        if public not in calls and not any(hasattr(c, "__umseitig_role__") for c in calls):
            offending.append(route.path)
    assert offending == []
    # guards against the walk finding no routes and passing vacuously
    assert len(checked) >= ROUTE_COUNT


def test_every_admin_route_is_in_the_matrix(settings: Settings) -> None:
    """An admin-only route without a matrix row would never be tried with a viewer or editor."""
    rows = [(method, path.split("?")[0]) for method, path, _, role in ROUTES if role == "admin"]
    missing = []
    for ctx in iter_route_contexts(create_app(settings).routes):
        route = ctx.original_route
        if not isinstance(route, APIRoute):
            continue
        if not any(
            getattr(c, "__umseitig_role__", None) == Role.admin for c in _calls(route.dependant)
        ):
            continue
        shape = re.compile(re.sub(r"\{[^}]+\}", "[^/]+", route.path))
        for method in route.methods or ():
            if not any(m == method and shape.fullmatch(path) for m, path in rows):
                missing.append(f"{method} {route.path}")
    assert missing == []


def test_public_routes(client: TestClient) -> None:
    assert client.get("/health/live").status_code == 200
    # /metrics needs no login: it is off without a token and guarded by the token with one
    assert client.get("/metrics").status_code == 404
    assert client.get("/api/v1/setup").status_code == 200
    assert client.get("/api/v1/auth/config").status_code == 200
    assert client.get("/api/v1/auth/oidc/start", follow_redirects=False).status_code == 404
    assert client.get("/api/v1/auth/oidc/callback", follow_redirects=False).status_code == 404


@pytest.mark.parametrize("actor", ["anonymous", *ROLES])
@pytest.mark.parametrize(("method", "path", "body", "min_role"), ROUTES)
def test_role_matrix(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
    db: Session,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    min_role: str,
    actor: str,
    settings: Settings,
    tmp_path: Path,
) -> None:
    target = make_user("viewer", username="target")
    session = ImportSession(
        user_id=target.id, kind="folder", pairing_mode="two_page", expects_envelope=False
    )
    album, tag = (
        Album(
            name="Album",
            period_text="1974",
            period_start=date(1974, 1, 1),
            period_end=date(1974, 12, 31),
        ),
        Tag(name="Tag", name_key="tag"),
    )
    db.add_all([session, album, tag])
    db.add(AiReader(slot="reader_1", url=MODEL_URL, model="m", enabled=False))
    photo = Photo(id=PHOTO_ID, visible=True, caption="b")
    db.add(photo)
    db.add(CustomPlace(id=CUSTOM_PLACE_ID, name="Haus", aliases=[], latitude=1.0, longitude=2.0))
    db.add_all(
        [
            ExportTarget(id=TARGET_ID, name="Disk", type="folder", settings={}),
            ExportTarget(id=SPARE_TARGET_ID, name="Spare", type="folder", settings={}),
        ]
    )
    db.flush()
    db.add(ExportRun(id=RUN_ID, target_id=TARGET_ID, template="", content_language="de"))
    db.flush()
    db.add(ExportItem(run_id=RUN_ID, photo_id=PHOTO_ID, photo_version=1, state="failed"))
    stored = store_original(settings.data_dir, make_image(tmp_path / "a.jpg"), max_bytes=MAX)
    file = SourceFile(
        channel="upload",
        original_name="a.jpg",
        state="imported",
        stored_relpath=stored.relpath,
        media_type=stored.media_type,
    )
    db.add(file)
    db.flush()
    front = PhotoSide(
        source_file_id=file.id, page_index=0, kind="front", photo_id=photo.id, width=1, height=1
    )
    db.add(front)
    db.add(
        Suggestion(
            id=SUGGESTION_ID,
            photo_id=photo.id,
            field="names",
            value="Opa",
            value_key="opa",
            origin="model",
            reading_ids=[],
        )
    )
    db.add(
        ChangeLog(
            id=CHANGE_ID,
            photo_id=photo.id,
            field="caption",
            old_value="a",
            new_value="b",
            batch_id=BATCH_ID,
        )
    )
    db.commit()
    jpeg = settings.data_dir / preview_relpaths(front.id, 0)["full"]
    jpeg.parent.mkdir(parents=True)
    jpeg.write_bytes(b"jpeg")
    if actor != "anonymous":
        login_as(actor)
    response = client.request(
        method,
        path.format(
            id=target.id,
            session=session.id,
            album=album.id,
            tag=tag.id,
            photo=PHOTO_ID,
            batch=BATCH_ID,
            side=front.id,
            target=TARGET_ID,
            spare=SPARE_TARGET_ID,
            run=RUN_ID,
            suggestion=SUGGESTION_ID,
            custom_place=CUSTOM_PLACE_ID,
        ),
        json=body,
        headers={"X-Umseitig": "1"},
    )
    if actor == "anonymous":
        assert response.status_code == 401
    elif ROLES.index(actor) < ROLES.index(min_role):
        assert response.status_code == 403
    else:
        assert response.status_code < 400


@pytest.mark.parametrize("actor", ["anonymous", *ROLES])
def test_stop_session_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
    db: Session,
    actor: str,
) -> None:
    owner = make_user("editor", username="owner")
    session = ImportSession(
        user_id=owner.id, kind="folder", pairing_mode="two_page", expects_envelope=False
    )
    db.add(session)
    db.commit()
    if actor != "anonymous":
        login_as(actor)
    response = client.post(f"/api/v1/sessions/{session.id}/stop", headers={"X-Umseitig": "1"})
    # editors who do not own the session are refused, admins may stop any
    expected = {"anonymous": 401, "viewer": 403, "editor": 403, "admin": 200}[actor]
    assert response.status_code == expected


@pytest.mark.parametrize("actor", ["anonymous", *ROLES])
def test_switch_mode_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
    db: Session,
    actor: str,
) -> None:
    owner = make_user("editor", username="owner")
    session = ImportSession(
        user_id=owner.id,
        kind="folder",
        pairing_mode="two_page",
        expects_envelope=False,
        state="checking",
    )
    db.add(session)
    db.commit()
    if actor != "anonymous":
        login_as(actor)
    body = {"pairing_mode": "scan_order"}
    response = client.post(
        f"/api/v1/sessions/{session.id}/mode", json=body, headers={"X-Umseitig": "1"}
    )
    # like stop: viewers and editors who do not own the session are refused, admins may switch any
    expected = {"anonymous": 401, "viewer": 403, "editor": 403, "admin": 200}[actor]
    assert response.status_code == expected
