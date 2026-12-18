from collections.abc import Callable
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from umseitig.app import create_app
from umseitig.auth.deps import public
from umseitig.config import Settings
from umseitig.models import User

ROLES = ["viewer", "editor", "admin"]
M1_ROUTE_COUNT = 13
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
    assert len(checked) >= M1_ROUTE_COUNT


def test_public_routes(client: TestClient) -> None:
    assert client.get("/health/live").status_code == 200
    assert client.get("/api/v1/setup").status_code == 200


@pytest.mark.parametrize("actor", ["anonymous", *ROLES])
@pytest.mark.parametrize(("method", "path", "body", "min_role"), ROUTES)
def test_role_matrix(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
    method: str,
    path: str,
    body: dict[str, Any] | None,
    min_role: str,
    actor: str,
) -> None:
    target = make_user("viewer", username="target")
    if actor != "anonymous":
        login_as(actor)
    response = client.request(
        method, path.format(id=target.id), json=body, headers={"X-Umseitig": "1"}
    )
    if actor == "anonymous":
        assert response.status_code == 401
    elif ROLES.index(actor) < ROLES.index(min_role):
        assert response.status_code == 403
    else:
        assert response.status_code < 400
