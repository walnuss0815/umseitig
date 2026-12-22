import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.models import ExportRun, ExportTarget

KEY = "immich-api-key-value"
IMMICH = {"name": "Immich", "type": "immich", "settings": {"url": "https://immich.lan"}}


@pytest.fixture
def admin(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("admin")


def make_folder(client: TestClient, name: str = "Disk", **settings: Any) -> dict[str, Any]:
    response = client.post(
        "/api/v1/targets", json={"name": name, "type": "folder", "settings": settings}
    )
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


def test_folder_target_defaults(admin: TestClient) -> None:
    target = make_folder(admin)
    assert target["settings"] == {
        "subfolder": "",
        "pattern": "{date}_{number}.jpg",
        "parallel_exports": 4,
    }
    assert (target["enabled"], target["has_key"]) == (True, False)
    assert admin.get(f"/api/v1/targets/{target['id']}").json() == target


def test_parallel_exports_defaults_to_four(admin: TestClient) -> None:
    assert make_folder(admin)["settings"]["parallel_exports"] == 4
    created = admin.post("/api/v1/targets", json={**IMMICH, "api_key": KEY})
    assert created.json()["settings"]["parallel_exports"] == 4


@pytest.mark.parametrize("kind", ["folder", "immich"])
def test_parallel_exports_range(admin: TestClient, kind: str) -> None:
    def create(number: int, value: int) -> Any:
        body: dict[str, Any] = {"name": f"t{number}", "type": kind, "settings": {}}
        body["settings"]["parallel_exports"] = value
        if kind == "immich":
            body |= {"settings": {**body["settings"], "url": "https://immich.lan"}, "api_key": KEY}
        return admin.post("/api/v1/targets", json=body)

    for number, value in enumerate((9, 0)):
        response = create(number, value)
        assert response.status_code == 422
        assert response.json() == {"detail": "invalid_settings", "fields": ["parallel_exports"]}
    assert [create(n + 2, v).status_code for n, v in enumerate((8, 1))] == [201, 201]


def test_subfolder_is_relative_and_sanitized(admin: TestClient) -> None:
    assert make_folder(admin, "a", subfolder="kids//2024/./Ferien")["settings"]["subfolder"] == (
        "kids/2024/Ferien"
    )
    assert make_folder(admin, "b", subfolder=".hidden/x:y")["settings"]["subfolder"] == "hidden/x_y"
    for bad in ["../x", "a/../b", "/etc", "\\share"]:
        response = admin.post(
            "/api/v1/targets",
            json={"name": "c", "type": "folder", "settings": {"subfolder": bad}},
        )
        assert response.status_code == 422, bad
        assert response.json()["detail"] == "invalid_settings"


def test_pattern_is_checked(admin: TestClient) -> None:
    response = admin.post(
        "/api/v1/targets",
        json={"name": "x", "type": "folder", "settings": {"pattern": "{date}.jpg"}},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid_settings", "fields": ["pattern"]}


def test_immich_key_is_write_only_and_encrypted(
    admin: TestClient, db: Session, settings: Settings
) -> None:
    created = admin.post("/api/v1/targets", json={**IMMICH, "api_key": KEY})
    assert created.status_code == 201
    target = created.json()
    assert target["has_key"] is True
    assert KEY not in created.text
    listed = admin.get("/api/v1/targets")
    one = admin.get(f"/api/v1/targets/{target['id']}")
    patched = admin.patch(f"/api/v1/targets/{target['id']}", json={"name": "Renamed"})
    for response in (listed, one, patched):
        assert KEY not in response.text
        assert "secret" not in response.text and "api_key" not in response.text
    row = db.scalars(select(ExportTarget)).one()
    assert row.secret is not None and KEY.encode() not in row.secret
    assert secrets.decrypt(settings, row.secret) == KEY
    # a new key replaces the old one
    admin.patch(f"/api/v1/targets/{target['id']}", json={"api_key": "other-key"})
    db.refresh(row)
    assert row.secret is not None and secrets.decrypt(settings, row.secret) == "other-key"


def test_immich_needs_url_and_key(admin: TestClient) -> None:
    no_key = admin.post("/api/v1/targets", json=IMMICH)
    assert (no_key.status_code, no_key.json()["detail"]) == (422, "api_key_required")
    no_url = admin.post("/api/v1/targets", json={**IMMICH, "settings": {}, "api_key": KEY})
    assert no_url.json() == {"detail": "invalid_settings", "fields": ["url"]}
    bad_url = admin.post(
        "/api/v1/targets", json={**IMMICH, "settings": {"url": "ftp://x"}, "api_key": KEY}
    )
    assert bad_url.status_code == 422
    assert KEY not in bad_url.text


def test_folder_has_no_key(admin: TestClient) -> None:
    response = admin.post(
        "/api/v1/targets", json={"name": "d", "type": "folder", "api_key": "nope"}
    )
    assert response.status_code == 422
    target = make_folder(admin)
    assert admin.patch(f"/api/v1/targets/{target['id']}", json={"api_key": "x"}).status_code == 422


def test_names_are_unique(admin: TestClient) -> None:
    make_folder(admin, "Disk")
    again = admin.post("/api/v1/targets", json={"name": "disk", "type": "folder"})
    assert (again.status_code, again.json()["detail"]) == (409, "name_taken")
    other = make_folder(admin, "Other")
    clash = admin.patch(f"/api/v1/targets/{other['id']}", json={"name": "DISK"})
    assert clash.status_code == 409
    assert admin.patch(f"/api/v1/targets/{other['id']}", json={"name": "Other"}).status_code == 200


def test_patch_changes_settings_and_enabled(admin: TestClient) -> None:
    target = make_folder(admin)
    patched = admin.patch(
        f"/api/v1/targets/{target['id']}",
        json={"settings": {"subfolder": "new"}, "enabled": False},
    ).json()
    assert patched["settings"]["subfolder"] == "new"
    assert patched["enabled"] is False
    bad = admin.patch(f"/api/v1/targets/{target['id']}", json={"settings": {"subfolder": ".."}})
    assert bad.status_code == 422


def test_delete_without_runs(admin: TestClient) -> None:
    target = make_folder(admin)
    assert admin.delete(f"/api/v1/targets/{target['id']}").status_code == 204
    assert admin.get(f"/api/v1/targets/{target['id']}").status_code == 404


def test_delete_is_refused_once_there_are_runs(admin: TestClient, db: Session) -> None:
    target = make_folder(admin)
    db.add(
        ExportRun(
            target_id=uuid.UUID(target["id"]), template="", content_language="de", state="done"
        )
    )
    db.commit()
    response = admin.delete(f"/api/v1/targets/{target['id']}")
    assert (response.status_code, response.json()["detail"]) == (409, "target_in_use")
    assert (
        admin.patch(f"/api/v1/targets/{target['id']}", json={"enabled": False}).status_code == 200
    )


def test_editors_see_enabled_targets_without_settings(
    client: TestClient, login_as: Callable[[str], TestClient], make_user: Callable[..., Any]
) -> None:
    admin = login_as("admin")
    make_folder(admin, "On", subfolder="secret-place")
    off = make_folder(admin, "Off")
    admin.patch(f"/api/v1/targets/{off['id']}", json={"enabled": False})
    assert len(admin.get("/api/v1/targets").json()) == 2
    make_user("editor")
    assert client.post("/api/v1/auth/logout").status_code == 204
    client.post("/api/v1/auth/login", json={"username": "editor", "password": "password123"})
    seen = client.get("/api/v1/targets").json()
    assert [t["name"] for t in seen] == ["On"]
    assert seen[0]["settings"] is None
    assert client.get(f"/api/v1/targets/{seen[0]['id']}").status_code == 403
