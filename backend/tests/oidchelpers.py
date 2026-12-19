import base64
import hashlib
import json
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from joserfc import jwt
from joserfc.jwk import ECKey, KeySet

ISSUER = "https://idp.test"
CLIENT_ID = "umseitig"
CLIENT_SECRET = "s3cret"  # noqa: S105
BASE_URL = "https://umseitig.test"


class FakeProvider:
    """An identity provider behind an httpx2 MockTransport: discovery, JWKS, token, userinfo."""

    def __init__(self) -> None:
        self.key = ECKey.generate_key("P-256", {"kid": "k1", "use": "sig"})
        self.published: list[Any] = [self.key]
        self.auth_methods: list[str] | None = ["client_secret_basic", "client_secret_post"]
        self.userinfo_endpoint: str | None = f"{ISSUER}/userinfo"
        self.userinfo: dict[str, Any] = {}
        self.hits: dict[str, int] = {}
        self.codes: dict[str, dict[str, Any]] = {}
        self.token_requests: list[httpx2.Request] = []
        self.token_override: dict[str, Any] = {}
        self.jwk_override: dict[str, Any] = {}
        self.down: set[str] = set()
        self.pad: dict[str, int] = {}
        self.transport = httpx2.MockTransport(self.handle)

    def discovery(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/authorize",
            "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks",
        }
        if self.auth_methods is not None:
            doc["token_endpoint_auth_methods_supported"] = self.auth_methods
        if self.userinfo_endpoint:
            doc["userinfo_endpoint"] = self.userinfo_endpoint
        return doc

    def rotate(self, kid: str, *, keep_old: bool = False) -> None:
        self.key = ECKey.generate_key("P-256", {"kid": kid, "use": "sig"})
        self.published = [*self.published, self.key] if keep_old else [self.key]

    def authorize(self, location: str, claims: dict[str, Any], **override: Any) -> str:
        """Plays the user's part at the provider: returns the code for an authorization URL."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        code = secrets.token_urlsafe(16)
        self.codes[code] = {
            "challenge": query["code_challenge"],
            "method": query["code_challenge_method"],
            "redirect_uri": query["redirect_uri"],
            "claims": {"nonce": query["nonce"], **claims} | override,
        }
        return code

    def sign(self, claims: dict[str, Any], key: ECKey | None = None) -> str:
        now = int(time.time())
        base = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "sub": "sub-1",
        }
        signing = key or self.key
        header = {"alg": "ES256", "kid": signing.kid}
        return jwt.encode(header, {**base, **claims}, signing)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = urlsplit(str(request.url)).path
        self.hits[path] = self.hits.get(path, 0) + 1
        if path in self.down:
            return httpx2.Response(503)
        if path == "/.well-known/openid-configuration":
            return self.reply(path, self.discovery())
        if path == "/jwks":
            jwks = KeySet(self.published).as_dict(private=False)
            keys = [{**k, **self.jwk_override} for k in jwks["keys"]]
            return self.reply(
                path, {"keys": [{k: v for k, v in j.items() if v is not None} for j in keys]}
            )
        if path == "/userinfo":
            if request.headers.get("authorization") != "Bearer access-token":
                return httpx2.Response(401)
            return self.reply(path, self.userinfo)
        if path == "/token":
            return self.token(request)
        return httpx2.Response(404)

    def reply(self, path: str, body: dict[str, Any]) -> httpx2.Response:
        # trailing blanks keep the JSON valid while making the body as large as asked
        content = json.dumps(body) + " " * self.pad.get(path, 0)
        return httpx2.Response(200, content=content, headers={"content-type": "application/json"})

    def token(self, request: httpx2.Request) -> httpx2.Response:
        self.token_requests.append(request)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        stored = self.codes.pop(form.get("code", ""), None)
        if stored is None or form.get("grant_type") != "authorization_code":
            return httpx2.Response(400, json={"error": "invalid_grant"})
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        verifier_hash = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if stored["method"] != "S256" or verifier_hash != stored["challenge"]:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        if form.get("redirect_uri") != stored["redirect_uri"]:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        basic = "Basic " + base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        authenticated = request.headers.get("authorization") == basic or (
            form.get("client_id") == CLIENT_ID and form.get("client_secret") == CLIENT_SECRET
        )
        if not authenticated:
            return httpx2.Response(401, json={"error": "invalid_client"})
        body = {
            "access_token": "access-token",
            "token_type": "Bearer",
            "id_token": self.sign(stored["claims"]),
        } | self.token_override
        return self.reply("/token", body)
