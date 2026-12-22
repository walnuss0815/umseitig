import base64
import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import ECKey, OctKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.oidchelpers import BASE_URL, CLIENT_ID, ISSUER, FakeProvider
from umseitig.auth.oidc import REGISTRY, OidcClient
from umseitig.auth.sessions import COOKIE_NAME
from umseitig.config import Settings
from umseitig.models import LoginSession, User

CLAIMS = {
    "sub": "sub-1",
    "preferred_username": "Alice",
    "name": "Alice Example",
    "email": "alice@example.com",
    "groups": ["admins"],
}


def start(client: TestClient, return_to: str | None = None) -> httpx2.Response:
    params = {"return_to": return_to} if return_to is not None else {}
    response = client.get("/api/v1/auth/oidc/start", params=params, follow_redirects=False)
    assert response.status_code == 303
    return response


def sign_in(
    client: TestClient,
    provider: FakeProvider,
    claims: dict[str, Any] | None = None,
    *,
    return_to: str | None = None,
    **override: Any,
) -> httpx2.Response:
    location = start(client, return_to).headers["location"]
    code = provider.authorize(location, {**CLAIMS, **(claims or {})}, **override)
    state = parse_qs(urlsplit(location).query)["state"][0]
    return client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )


def error_code(response: httpx2.Response) -> str:
    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert location.path == "/login"
    return parse_qs(location.query)["oidc_error"][0]


def assert_signed_in(client: TestClient) -> None:
    assert client.get("/api/v1/users/me").status_code == 200


def assert_signed_out(client: TestClient) -> None:
    assert COOKIE_NAME not in client.cookies
    assert client.get("/api/v1/users/me").status_code == 401


def users(db: Session) -> dict[str, User]:
    db.expire_all()
    return {u.username: u for u in db.scalars(select(User))}


@pytest.fixture
def admin(make_user: Callable[..., User]) -> User:
    return make_user("admin", username="root")


def test_start_redirects_to_the_provider(oidc_client: TestClient, provider: FakeProvider) -> None:
    response = start(oidc_client)
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{ISSUER}/authorize"
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == f"{BASE_URL}/api/v1/auth/oidc/callback"
    assert query["scope"] == "openid profile email groups"
    assert query["code_challenge_method"] == "S256"
    assert len(query["code_challenge"]) == 43
    assert query["state"] != query["nonce"]
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=lax" in cookie
    assert query["code_challenge"] not in cookie


def test_each_start_uses_fresh_values(oidc_client: TestClient) -> None:
    first = parse_qs(urlsplit(start(oidc_client).headers["location"]).query)
    second = parse_qs(urlsplit(start(oidc_client).headers["location"]).query)
    for name in ("state", "nonce", "code_challenge"):
        assert first[name] != second[name]


def test_sign_in_creates_the_user_and_a_session(
    oidc_client: TestClient, provider: FakeProvider, db: Session, admin: User
) -> None:
    response = sign_in(oidc_client, provider)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert_signed_in(oidc_client)
    me = oidc_client.get("/api/v1/users/me").json()
    assert (me["username"], me["display_name"], me["email"]) == (
        "alice",
        "Alice Example",
        "alice@example.com",
    )
    assert me["role"] == "admin"
    user = users(db)["alice"]
    assert (user.oidc_issuer, user.oidc_subject, user.password_hash) == (ISSUER, "sub-1", None)
    assert db.scalars(select(LoginSession).where(LoginSession.user_id == user.id)).first()


def test_the_first_sign_in_creates_the_import_folder(
    oidc_client: TestClient, provider: FakeProvider, settings: Settings, admin: User
) -> None:
    assert sign_in(oidc_client, provider).status_code == 303
    assert (settings.import_dir / "alice").is_dir()


def test_the_state_cookie_is_used_once(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    state = parse_qs(urlsplit(location).query)["state"][0]
    params = {"code": code, "state": state}
    first = oidc_client.get("/api/v1/auth/oidc/callback", params=params, follow_redirects=False)
    assert first.status_code == 303
    assert "umseitig_oidc=" in first.headers["set-cookie"]
    assert "Max-Age=0" in first.headers["set-cookie"]
    oidc_client.cookies.clear()
    replay = oidc_client.get("/api/v1/auth/oidc/callback", params=params, follow_redirects=False)
    assert error_code(replay) == "invalid_state"


def test_pkce_verifier_is_sent_and_matches_the_challenge(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    state = parse_qs(urlsplit(location).query)["state"][0]
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert response.status_code == 303
    body = parse_qs(provider.token_requests[0].content.decode())
    challenge = parse_qs(urlsplit(location).query)["code_challenge"][0]
    digest = hashlib.sha256(body["code_verifier"][0].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == challenge
    assert body["redirect_uri"] == [f"{BASE_URL}/api/v1/auth/oidc/callback"]


def test_a_wrong_verifier_is_refused_by_the_provider(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    provider.codes[code]["challenge"] = "x" * 43
    state = parse_qs(urlsplit(location).query)["state"][0]
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "token_exchange"
    assert_signed_out(oidc_client)


@pytest.mark.parametrize(
    ("methods", "basic"),
    [(["client_secret_basic"], True), (None, True), (["client_secret_post"], False)],
)
def test_client_authentication_follows_discovery(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    methods: list[str] | None,
    basic: bool,
) -> None:
    provider.auth_methods = methods
    assert sign_in(oidc_client, provider).status_code == 303
    request = provider.token_requests[0]
    assert request.headers.get("authorization", "").startswith("Basic ") is basic
    assert ("client_secret=" in request.content.decode()) is not basic
    assert_signed_in(oidc_client)


def test_state_mismatch(oidc_client: TestClient, provider: FakeProvider, admin: User) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback",
        params={"code": code, "state": "forged"},
        follow_redirects=False,
    )
    assert error_code(response) == "invalid_state"
    assert provider.token_requests == []
    assert_signed_out(oidc_client)


def test_callback_without_the_cookie(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    state = parse_qs(urlsplit(location).query)["state"][0]
    oidc_client.cookies.clear()
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "invalid_state"


def test_a_tampered_cookie_is_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    state = parse_qs(urlsplit(location).query)["state"][0]
    value = oidc_client.cookies["umseitig_oidc"]
    payload, _, signature = value.rpartition(".")
    oidc_client.cookies.set("umseitig_oidc", f"{payload}x.{signature}")
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "invalid_state"


def test_the_state_cookie_expires_after_ten_minutes(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    state = parse_qs(urlsplit(location).query)["state"][0]
    oidc.clock = lambda: time.time() + 601
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "invalid_state"


def test_provider_error(oidc_client: TestClient, provider: FakeProvider) -> None:
    start(oidc_client)
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"error": "access_denied"}, follow_redirects=False
    )
    assert error_code(response) == "provider_error"
    assert "Max-Age=0" in response.headers["set-cookie"]


@pytest.mark.parametrize(
    "override",
    [
        {"nonce": "other"},
        {"nonce": None},
        {"exp": int(time.time()) - 3600},
        {"aud": "someone-else"},
        {"aud": ["someone-else", "another"]},
        {"iss": "https://evil.test"},
        {"sub": None},
        {"iat": None},
        {"iat": int(time.time()) + 3600},
    ],
)
def test_invalid_id_tokens(
    oidc_client: TestClient, provider: FakeProvider, admin: User, override: dict[str, Any]
) -> None:
    response = sign_in(oidc_client, provider, **override)
    assert error_code(response) == "invalid_token"
    assert_signed_out(oidc_client)


def test_audience_list_with_the_client_id(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    sign_in(oidc_client, provider, aud=["other", CLIENT_ID], azp=CLIENT_ID)
    assert_signed_in(oidc_client)


def test_several_audiences_need_the_authorised_party(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    response = sign_in(oidc_client, provider, aud=["other", CLIENT_ID])
    assert error_code(response) == "invalid_token"


def test_audience_list_with_another_authorised_party(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    response = sign_in(oidc_client, provider, aud=["other", CLIENT_ID], azp="other")
    assert error_code(response) == "invalid_token"


def test_a_token_signed_by_another_key_is_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    rogue = ECKey.generate_key("P-256", {"kid": "k1"})
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    provider.token_override["id_token"] = provider.sign(provider.codes[code]["claims"], rogue)
    state = parse_qs(urlsplit(location).query)["state"][0]
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "invalid_token"


def test_symmetric_algorithms_are_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    now = int(time.time())
    claims = {**provider.codes[code]["claims"], "iss": ISSUER, "aud": CLIENT_ID, "exp": now + 99}
    forged = jwt.encode({"alg": "HS256", "kid": "k1"}, claims, OctKey.import_key("k" * 32))
    provider.token_override["id_token"] = forged
    state = parse_qs(urlsplit(location).query)["state"][0]
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "invalid_token"


def test_the_signing_key_is_cached_and_refetched_for_an_unknown_kid(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    sign_in(oidc_client, provider)
    sign_in(oidc_client, provider, {"sub": "sub-2", "preferred_username": "bob"})
    assert provider.hits["/jwks"] == 1
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    oidc.clock = lambda: time.time() + 61
    provider.rotate("k2")
    response = sign_in(oidc_client, provider, {"sub": "sub-3", "preferred_username": "carol"})
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert provider.hits["/jwks"] == 2


def test_an_unknown_kid_is_refetched_once_then_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    sign_in(oidc_client, provider)
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    oidc.clock = lambda: time.time() + 61
    provider.key = ECKey.generate_key("P-256", {"kid": "unpublished"})
    response = sign_in(oidc_client, provider)
    assert error_code(response) == "invalid_token"
    assert provider.hits["/jwks"] == 2


def test_forced_key_refetches_are_a_minute_apart(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    sign_in(oidc_client, provider)
    provider.key = ECKey.generate_key("P-256", {"kid": "unpublished"})
    for _ in range(3):
        assert error_code(sign_in(oidc_client, provider)) == "invalid_token"
    assert provider.hits["/jwks"] == 1
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    oidc.clock = lambda: time.time() + 61
    assert error_code(sign_in(oidc_client, provider)) == "invalid_token"
    assert provider.hits["/jwks"] == 2


def test_the_signing_key_cache_expires(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    base = time.time()
    oidc.clock = lambda: base
    oidc.keys()
    oidc.keys()
    assert provider.hits["/jwks"] == 1
    oidc.clock = lambda: base + 24 * 3600
    oidc.keys()
    assert provider.hits["/jwks"] == 2


def test_discovery_is_cached_with_a_ttl(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    base = time.time()
    oidc.clock = lambda: base
    sign_in(oidc_client, provider)
    sign_in(oidc_client, provider)
    assert provider.hits["/.well-known/openid-configuration"] == 1
    oidc.clock = lambda: base + 24 * 3600
    oidc.discover()
    assert provider.hits["/.well-known/openid-configuration"] == 2


def test_discovery_must_name_the_configured_issuer(
    oidc_client: TestClient, provider: FakeProvider, admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeProvider, "discovery", lambda self: {"issuer": "https://other.test"})
    response = oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)
    assert response.status_code == 303
    assert error_code(response) == "unavailable"


def test_an_unreachable_provider(oidc_client: TestClient, admin: User) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("down")

    oidc_client.app.state.oidc = OidcClient(  # type: ignore[attr-defined]
        oidc_client.app.state.settings,  # type: ignore[attr-defined]
        transport=httpx2.MockTransport(refuse),
    )
    response = oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)
    assert error_code(response) == "unavailable"


@pytest.mark.parametrize(
    ("groups", "role"),
    [
        (["admins"], "admin"),
        (["editors"], "editor"),
        (["viewers"], "viewer"),
        (["viewers", "editors", "admins"], "admin"),
        (["viewers", "editors"], "editor"),
        ("editors", "editor"),
    ],
)
def test_role_from_groups(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    db: Session,
    groups: Any,
    role: str,
) -> None:
    sign_in(oidc_client, provider, {"groups": groups})
    assert users(db)["alice"].role == role


@pytest.mark.parametrize("groups", [[], ["other"], None, "other"])
def test_no_matching_group_is_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session, groups: Any
) -> None:
    provider.userinfo_endpoint = None
    response = sign_in(oidc_client, provider, {"groups": groups})
    assert error_code(response) == "no_group"
    assert set(users(db)) == {"root"}
    assert_signed_out(oidc_client)


def test_an_empty_viewer_list_makes_everyone_a_viewer(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    db: Session,
    oidc_settings: Settings,
) -> None:
    oidc_settings.oidc_viewer_groups = []
    sign_in(oidc_client, provider, {"groups": ["other"]})
    assert users(db)["alice"].role == "viewer"
    sign_in(oidc_client, provider, {"groups": ["editors"]})
    assert users(db)["alice"].role == "editor"


def test_no_group_lists_at_all_makes_everyone_a_viewer_without_asking_for_groups(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    db: Session,
    oidc_settings: Settings,
) -> None:
    oidc_settings.oidc_admin_groups = oidc_settings.oidc_editor_groups = []
    oidc_settings.oidc_viewer_groups = []
    sign_in(oidc_client, provider, {"groups": None})
    assert users(db)["alice"].role == "viewer"
    assert "/userinfo" not in provider.hits


def test_a_custom_groups_claim(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    db: Session,
    oidc_settings: Settings,
) -> None:
    oidc_settings.oidc_groups_claim = "roles"
    sign_in(oidc_client, provider, {"groups": ["admins"], "roles": ["editors"]})
    assert users(db)["alice"].role == "editor"


def test_groups_come_from_userinfo_when_the_id_token_has_none(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    provider.userinfo = {"sub": "sub-1", "groups": ["editors"]}
    sign_in(oidc_client, provider, {"groups": None})
    assert users(db)["alice"].role == "editor"
    assert provider.hits["/userinfo"] == 1


def test_userinfo_is_not_called_when_the_id_token_has_groups(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    sign_in(oidc_client, provider)
    assert "/userinfo" not in provider.hits


def test_userinfo_for_another_subject_is_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    provider.userinfo = {"sub": "someone-else", "groups": ["admins"]}
    response = sign_in(oidc_client, provider, {"groups": None})
    assert error_code(response) == "invalid_token"
    assert_signed_out(oidc_client)


def test_no_userinfo_endpoint_means_no_groups(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    provider.userinfo_endpoint = None
    response = sign_in(oidc_client, provider, {"groups": None})
    assert error_code(response) == "no_group"
    assert "/userinfo" not in provider.hits


def test_a_second_sign_in_reuses_the_user_and_recomputes_the_role(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider)
    sign_in(oidc_client, provider, {"groups": ["viewers"], "preferred_username": "Renamed"})
    found = users(db)
    assert sorted(found) == ["alice", "root"]
    assert found["alice"].role == "viewer"


def test_name_and_email_follow_the_provider(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider)
    sign_in(oidc_client, provider, {"name": "Alice B", "email": "b@example.com"})
    user = users(db)["alice"]
    assert (user.display_name, user.email) == ("Alice B", "b@example.com")


@pytest.mark.parametrize(
    ("claims", "pattern"),
    [
        ({"preferred_username": "  Bob_1 "}, "bob_1"),
        ({"preferred_username": None, "email": "dave@example.com"}, "dave"),
        (
            {"preferred_username": None, "email": "Carol.Smith@example.com"},
            "carol-smith-[0-9a-f]{6}",
        ),
        ({"preferred_username": "Ünal Ö.Ünsal"}, "unal-o-unsal-[0-9a-f]{6}"),
        ({"preferred_username": None, "email": None}, "user-[0-9a-f]{6}"),
        ({"preferred_username": "!!!"}, "user-[0-9a-f]{6}"),
    ],
)
def test_username_derivation(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    db: Session,
    claims: dict[str, Any],
    pattern: str,
) -> None:
    sign_in(oidc_client, provider, claims)
    (name,) = set(users(db)) - {"root"}
    assert re.fullmatch(pattern, name)


def test_a_long_username_is_shortened_with_the_suffix(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider, {"preferred_username": "x" * 40})
    (name,) = set(users(db)) - {"root"}
    assert len(name) <= 32
    assert re.fullmatch("x{25}-[0-9a-f]{6}", name)


def test_a_taken_username_gets_a_suffix_and_is_never_linked(
    oidc_client: TestClient, provider: FakeProvider, make_user: Callable[..., User], db: Session
) -> None:
    make_user("admin", username="root")
    local = make_user("editor", username="alice")
    local.email = "alice@example.com"
    db.commit()
    sign_in(oidc_client, provider)
    found = users(db)
    created = next(u for u in found.values() if u.oidc_subject == "sub-1")
    assert re.fullmatch("alice-[0-9a-f]{6}", created.username)
    assert (found["alice"].id, found["alice"].oidc_subject, found["alice"].role) == (
        local.id,
        None,
        "editor",
    )
    assert oidc_client.get("/api/v1/users/me").json()["id"] == str(created.id)


def test_two_subjects_with_the_same_name_get_different_usernames(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider)
    oidc_client.cookies.clear()
    sign_in(oidc_client, provider, {"sub": "sub-2"})
    oidc_client.cookies.clear()
    sign_in(oidc_client, provider, {"sub": "sub-3"})
    names = set(users(db)) - {"root"}
    assert len(names) == 3
    assert "alice" in names


def test_the_same_subject_at_another_issuer_is_another_user(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    db.add(
        User(
            username="old",
            display_name="Old",
            role="admin",
            language="en",
            oidc_issuer="https://old-idp.test",
            oidc_subject="sub-1",
        )
    )
    db.commit()
    sign_in(oidc_client, provider)
    assert users(db)["alice"].oidc_issuer == ISSUER


def test_a_disabled_user_is_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider)
    user = users(db)["alice"]
    user.disabled_at = user.created_at
    db.commit()
    oidc_client.cookies.clear()
    response = sign_in(oidc_client, provider)
    assert error_code(response) == "disabled"
    assert_signed_out(oidc_client)


def test_the_only_admin_keeps_admin_when_the_groups_say_otherwise(
    oidc_client: TestClient,
    provider: FakeProvider,
    db: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert sign_in(oidc_client, provider).status_code == 303
    assert users(db)["alice"].role == "admin"
    with caplog.at_level(logging.WARNING):
        sign_in(oidc_client, provider, {"groups": ["viewers"]})
    assert users(db)["alice"].role == "admin"
    assert "last admin" in caplog.text
    assert "sub-1" not in caplog.text


def test_an_admin_is_demoted_when_another_admin_remains(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider)
    sign_in(oidc_client, provider, {"groups": ["viewers"]})
    assert users(db)["alice"].role == "viewer"


def test_an_empty_database_only_accepts_an_admin(
    oidc_client: TestClient, provider: FakeProvider, db: Session
) -> None:
    response = sign_in(oidc_client, provider, {"groups": ["viewers"]})
    assert error_code(response) == "no_admin_yet"
    assert users(db) == {}
    assert oidc_client.get("/api/v1/setup").json() == {"needed": True}
    assert sign_in(oidc_client, provider).status_code == 303
    assert users(db)["alice"].role == "admin"
    assert oidc_client.get("/api/v1/setup").json() == {"needed": False}


@pytest.mark.parametrize(
    ("return_to", "expected"),
    [
        (None, "/"),
        ("/photos?album=1#x", "/photos?album=1#x"),
        ("/", "/"),
        ("//evil.test", "/"),
        ("//evil.test/photos", "/"),
        ("https://evil.test", "/"),
        ("http://evil.test/x", "/"),
        ("/\\evil.test", "/"),
        ("\\\\evil.test", "/"),
        ("/%0d%0aSet-Cookie:a=b", "/%0d%0aSet-Cookie:a=b"),
        ("/a\r\nSet-Cookie: a=b", "/"),
        ("javascript:alert(1)", "/"),
        ("photos", "/"),
        ("", "/"),
        ("/" + "a" * 3000, "/"),
    ],
)
def test_return_to_stays_on_this_site(
    oidc_client: TestClient,
    provider: FakeProvider,
    admin: User,
    return_to: str | None,
    expected: str,
) -> None:
    response = sign_in(oidc_client, provider, return_to=return_to)
    assert response.status_code == 303
    assert response.headers["location"] == expected


def test_oidc_users_cannot_use_passwords(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider)
    alice = users(db)["alice"]
    oidc_client.cookies.clear()
    response = oidc_client.post(
        "/api/v1/auth/login", json={"username": "alice", "password": "password123"}
    )
    assert response.status_code == 401
    login = oidc_client.post(
        "/api/v1/auth/login", json={"username": "root", "password": "password123"}
    )
    assert login.status_code == 200
    reset = oidc_client.post(
        f"/api/v1/users/{alice.id}/password", json={"new_password": "new-password123"}
    )
    assert reset.status_code == 409
    assert reset.json() == {"detail": "oidc_user"}
    db.refresh(alice)
    assert alice.password_hash is None


def test_auth_config(oidc_client: TestClient, oidc_settings: Settings) -> None:
    oidc_settings.oidc_button_label = "Sign in with Dex"
    assert oidc_client.get("/api/v1/auth/config").json() == {
        "oidc_enabled": True,
        "button_label": "Sign in with Dex",
        "local_login": True,
    }


def test_auth_config_without_oidc(client: TestClient) -> None:
    assert client.get("/api/v1/auth/config").json() == {
        "oidc_enabled": False,
        "button_label": "",
        "local_login": True,
    }


def test_oidc_routes_are_not_found_when_it_is_off(client: TestClient) -> None:
    assert client.get("/api/v1/auth/oidc/start", follow_redirects=False).status_code == 404
    assert client.get("/api/v1/auth/oidc/callback", follow_redirects=False).status_code == 404


@pytest.mark.parametrize("missing", ["oidc_issuer", "oidc_client_id", "base_url"])
def test_oidc_needs_issuer_client_and_base_url(oidc_settings: Settings, missing: str) -> None:
    assert oidc_settings.oidc_enabled
    setattr(oidc_settings, missing, "")
    assert not oidc_settings.oidc_enabled


def test_a_session_works_like_a_password_session(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    sign_in(oidc_client, provider)
    assert oidc_client.post("/api/v1/auth/logout").status_code == 204
    assert_signed_out(oidc_client)


def test_the_last_admin_keeps_admin_without_any_matching_group(
    oidc_client: TestClient, provider: FakeProvider, db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    sign_in(oidc_client, provider)
    with caplog.at_level(logging.WARNING):
        response = sign_in(oidc_client, provider, {"groups": ["other"]})
    assert response.status_code == 303
    assert users(db)["alice"].role == "admin"
    assert "last admin" in caplog.text


def test_losing_every_group_refuses_the_sign_in_and_ends_the_sessions(
    oidc_client: TestClient, provider: FakeProvider, admin: User, db: Session
) -> None:
    sign_in(oidc_client, provider, {"groups": ["viewers"]})
    assert_signed_in(oidc_client)
    response = sign_in(oidc_client, provider, {"groups": ["other"]})
    assert error_code(response) == "no_group"
    assert oidc_client.get("/api/v1/users/me").status_code == 401
    assert users(db)["alice"].role == "viewer"


def test_only_asymmetric_algorithms_are_allowed() -> None:
    allowed = set(REGISTRY.allowed or [])
    assert {"RS256", "ES256", "PS256", "EdDSA"} <= allowed
    assert allowed.isdisjoint({"none", "HS256", "HS384", "HS512"})


def test_an_unsigned_token_is_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    location = start(oidc_client).headers["location"]
    code = provider.authorize(location, CLAIMS)
    claims = {**provider.codes[code]["claims"], "iss": ISSUER, "aud": CLIENT_ID}
    claims["exp"] = int(time.time()) + 99

    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    provider.token_override["id_token"] = f"{part({'alg': 'none'})}.{part(claims)}."
    state = parse_qs(urlsplit(location).query)["state"][0]
    response = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert error_code(response) == "invalid_token"


def test_a_key_for_encryption_is_not_used_to_verify(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    provider.jwk_override = {"use": "enc"}
    assert error_code(sign_in(oidc_client, provider)) == "invalid_token"


def test_a_key_without_a_use_verifies(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    provider.jwk_override = {"use": None}
    assert sign_in(oidc_client, provider).status_code == 303


def test_a_key_that_may_not_verify_is_not_used(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    provider.jwk_override = {"use": None, "key_ops": ["encrypt"]}
    assert error_code(sign_in(oidc_client, provider)) == "invalid_token"


def test_a_failed_discovery_is_not_retried_for_half_a_minute(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    base = time.time()
    oidc.clock = lambda: base
    provider.down = {"/.well-known/openid-configuration"}
    assert error_code(oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)) == (
        "unavailable"
    )
    assert error_code(oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)) == (
        "unavailable"
    )
    assert provider.hits["/.well-known/openid-configuration"] == 1
    provider.down = set()
    oidc.clock = lambda: base + 29
    assert error_code(oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)) == (
        "unavailable"
    )
    oidc.clock = lambda: base + 31
    assert sign_in(oidc_client, provider).status_code == 303


def test_failed_keys_are_not_refetched_for_half_a_minute(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    base = time.time()
    oidc.clock = lambda: base
    provider.down = {"/jwks"}
    assert error_code(sign_in(oidc_client, provider)) == "unavailable"
    assert error_code(sign_in(oidc_client, provider)) == "unavailable"
    assert provider.hits["/jwks"] == 1
    provider.down = set()
    oidc.clock = lambda: base + 31
    assert sign_in(oidc_client, provider).status_code == 303


def test_provider_requests_time_out_after_ten_seconds_and_connect_after_three(
    oidc_client: TestClient,
) -> None:
    oidc: OidcClient = oidc_client.app.state.oidc  # type: ignore[attr-defined]
    assert oidc._http.timeout == httpx2.Timeout(10, connect=3)


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/.well-known/openid-configuration", "unavailable"),
        ("/jwks", "unavailable"),
        ("/token", "token_exchange"),
        ("/userinfo", "unavailable"),
    ],
)
def test_huge_provider_responses_are_refused(
    oidc_client: TestClient, provider: FakeProvider, admin: User, path: str, code: str
) -> None:
    provider.pad[path] = 2 * 1024 * 1024
    claims = {"groups": None} if path == "/userinfo" else {}
    provider.userinfo = {"sub": "sub-1", "groups": ["admins"]}
    if path == "/.well-known/openid-configuration":
        response = oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)
    else:
        response = sign_in(oidc_client, provider, claims)
    assert error_code(response) == code
    assert_signed_out(oidc_client)


def test_a_large_but_fine_response_is_accepted(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    provider.pad["/jwks"] = 512 * 1024
    assert sign_in(oidc_client, provider).status_code == 303


def test_failed_callbacks_are_rate_limited_per_address(
    oidc_client: TestClient, provider: FakeProvider
) -> None:
    for _ in range(5):
        response = oidc_client.get(
            "/api/v1/auth/oidc/callback", params={"code": "x", "state": "y"}, follow_redirects=False
        )
        assert error_code(response) == "invalid_state"
    blocked = oidc_client.get(
        "/api/v1/auth/oidc/callback", params={"code": "x", "state": "y"}, follow_redirects=False
    )
    assert error_code(blocked) == "rate_limited"
    assert provider.token_requests == []
    # a blocked address cannot start either; starting itself is not counted
    assert error_code(oidc_client.get("/api/v1/auth/oidc/start", follow_redirects=False)) == (
        "rate_limited"
    )


def test_starting_alone_is_not_counted(oidc_client: TestClient) -> None:
    for _ in range(12):
        start(oidc_client)


def test_successful_sign_ins_do_not_trip_the_limit(
    oidc_client: TestClient, provider: FakeProvider, admin: User
) -> None:
    for _ in range(8):
        assert sign_in(oidc_client, provider).status_code == 303
        oidc_client.cookies.clear()
