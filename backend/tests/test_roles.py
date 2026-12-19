from collections.abc import Callable
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from umseitig.app import create_app
from umseitig.auth.deps import public
from umseitig.config import Settings
from umseitig.models import Album, ImportSession, Tag, User

ROLES = ["viewer", "editor", "admin"]
ROUTE_COUNT = 42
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
]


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


def test_public_routes(client: TestClient) -> None:
    assert client.get("/health/live").status_code == 200
    assert client.get("/api/v1/setup").status_code == 200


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
) -> None:
    target = make_user("viewer", username="target")
    session = ImportSession(
        user_id=target.id, kind="folder", pairing_mode="two_page", expects_envelope=False
    )
    album, tag = Album(name="Album"), Tag(name="Tag", name_key="tag")
    db.add_all([session, album, tag])
    db.commit()
    if actor != "anonymous":
        login_as(actor)
    response = client.request(
        method,
        path.format(id=target.id, session=session.id, album=album.id, tag=tag.id),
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
