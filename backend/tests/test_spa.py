import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from umseitig.app import create_app
from umseitig.config import Settings

INDEX = "<html>umseitig</html>"


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    root = tmp_path / "static"
    (root / "_app").mkdir(parents=True)
    (root / "index.html").write_text(INDEX)
    (root / "_app" / "x.js").write_text("console.log(1);")
    (tmp_path / "secret.txt").write_text("secret")
    return root


@pytest.fixture
def spa(settings: Settings, static_dir: Path, engine: object) -> Iterator[TestClient]:
    app = create_app(settings.model_copy(update={"static_dir": static_dir}))
    yield TestClient(app, base_url="https://testserver")
    app.state.engine.dispose()


def test_static_file_served(spa: TestClient) -> None:
    response = spa.get("/_app/x.js")
    assert response.status_code == 200
    assert response.text == "console.log(1);"


def test_index_and_client_route_get_index(spa: TestClient) -> None:
    for path in ("/", "/settings/users"):
        response = spa.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.text == INDEX


def test_unknown_api_path_is_json_404(spa: TestClient) -> None:
    for path in ("/api/v1/nope", "/health/nope"):
        response = spa.get(path)
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")


def test_missing_asset_is_404(spa: TestClient) -> None:
    assert spa.get("/_app/missing.js").status_code == 404


def test_api_routes_still_work(spa: TestClient) -> None:
    assert spa.get("/health/live").json() == {"status": "ok"}
    assert spa.get("/api/v1/setup").status_code == 200


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_api_docs_are_not_served(spa: TestClient, path: str) -> None:
    text = spa.get(path).text.lower()
    assert not any(word in text for word in ("swagger", "openapi", "redoc"))


def test_path_traversal_gets_no_file(spa: TestClient) -> None:
    response = spa.get("/%2e%2e/secret.txt")
    assert "secret" not in response.text


def test_missing_static_dir_is_not_mounted(
    settings: Settings, tmp_path: Path, engine: object, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        app = create_app(settings.model_copy(update={"static_dir": tmp_path / "nope"}))
    app.state.engine.dispose()
    assert "nope" in caplog.text
    assert TestClient(app).get("/settings/users").status_code == 404


def test_nul_byte_in_path_gets_index(spa: TestClient) -> None:
    response = spa.get("/foo%00bar")
    assert response.status_code == 200
    assert response.text == INDEX
