"""Signs in through a real Dex (tests/oidc/dex.yaml); set UMSEITIG_TEST_DEX_URL to run it."""

import os
from collections.abc import Callable, Iterator
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from umseitig.app import create_app
from umseitig.config import Settings
from umseitig.models import User

DEX_URL = os.environ.get("UMSEITIG_TEST_DEX_URL", "")
BASE_URL = "http://127.0.0.1:8080"
CALLBACK = f"{BASE_URL}/api/v1/auth/oidc/callback"
PASSWORD = "test-password"  # noqa: S105

pytestmark = [
    pytest.mark.oidc,
    pytest.mark.timeout(300),  # talks to a real Dex over the network
    pytest.mark.skipif(not DEX_URL, reason="UMSEITIG_TEST_DEX_URL is not set"),
]


@pytest.fixture
def dex_client(settings: Settings, engine: Engine) -> Iterator[TestClient]:
    configured = settings.model_copy(
        update={
            "base_url": BASE_URL,
            "oidc_issuer": DEX_URL,
            "oidc_client_id": "umseitig",
            "oidc_client_secret": SecretStr("test-secret"),
            "oidc_admin_groups": ["umseitig-admins"],
            "oidc_editor_groups": ["umseitig-editors"],
            "oidc_viewer_groups": ["umseitig-viewers"],
        }
    )
    app = create_app(configured)
    yield TestClient(app, base_url=BASE_URL, headers={"X-Umseitig": "1"})
    app.state.engine.dispose()


def log_in_at_dex(authorization_url: str, login: str) -> str:
    """Plays the browser: follows redirects, fills in Dex's login form, returns the callback URL."""
    with httpx2.Client(follow_redirects=False, timeout=10) as browser:
        response = browser.get(authorization_url)
        for _ in range(10):
            if response.is_redirect:
                url = urljoin(str(response.url), response.headers["location"])
                if url.startswith(CALLBACK):
                    return url
                response = browser.get(url)
            else:
                assert response.status_code == 200
                assert 'name="login"' in response.text, response.text[:300]
                response = browser.post(
                    str(response.url), data={"login": f"{login}@example.com", "password": PASSWORD}
                )
    raise AssertionError("no redirect to the callback")


def sign_in(client: TestClient, login: str) -> httpx2.Response:
    start = client.get("/api/v1/auth/oidc/start", follow_redirects=False)
    assert start.status_code == 303
    callback = log_in_at_dex(start.headers["location"], login)
    query = urlsplit(callback).query
    return client.get(f"/api/v1/auth/oidc/callback?{query}", follow_redirects=False)


def test_admin_signs_in_and_creates_the_first_user(dex_client: TestClient, db: Session) -> None:
    response = sign_in(dex_client, "ada")
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    me = dex_client.get("/api/v1/users/me").json()
    assert (me["username"], me["display_name"], me["email"], me["role"]) == (
        "ada",
        "Ada Admin",
        "ada@example.com",
        "admin",
    )
    user = db.scalars(select(User)).one()
    assert (user.oidc_issuer, user.password_hash) == (DEX_URL, None)
    assert user.oidc_subject


@pytest.mark.parametrize(("login", "role"), [("eve", "editor"), ("vic", "viewer")])
def test_roles_follow_the_groups(
    dex_client: TestClient,
    make_user: Callable[..., User],
    db: Session,
    login: str,
    role: str,
) -> None:
    make_user("admin", username="root")
    assert sign_in(dex_client, login).status_code == 303
    assert dex_client.get("/api/v1/users/me").json()["role"] == role


def test_a_user_without_a_group_is_refused(
    dex_client: TestClient, make_user: Callable[..., User], db: Session
) -> None:
    make_user("admin", username="root")
    response = sign_in(dex_client, "nina")
    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert parse_qs(location.query) == {"oidc_error": ["no_group"]}
    assert dex_client.get("/api/v1/users/me").status_code == 401
    assert db.scalars(select(User.username)).all() == ["root"]


def test_signing_in_again_finds_the_same_user(dex_client: TestClient, db: Session) -> None:
    sign_in(dex_client, "ada")
    dex_client.cookies.clear()
    sign_in(dex_client, "ada")
    assert db.scalars(select(User.username)).all() == ["ada"]


def test_dex_enforces_pkce(dex_client: TestClient) -> None:
    location = dex_client.get("/api/v1/auth/oidc/start", follow_redirects=False).headers["location"]
    query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
    del query["code_challenge"], query["code_challenge_method"]
    callback = log_in_at_dex(f"{DEX_URL}/auth?{urlencode(query)}", "ada")
    answer = parse_qs(urlsplit(callback).query)
    assert "code" not in answer
    assert answer["error"] == ["invalid_request"]
    # and our callback turns the refusal into a login-page error
    response = dex_client.get(f"/api/v1/auth/oidc/callback?{urlsplit(callback).query}")
    assert parse_qs(urlsplit(str(response.url)).query) == {"oidc_error": ["provider_error"]}
