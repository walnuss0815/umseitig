import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus, urlencode, urlsplit

import httpx2
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError, JoseError
from joserfc.jwk import KeySet
from joserfc.jws import JWSRegistry

from umseitig.config import LOCAL_HOSTS, Settings

STATE_COOKIE = "umseitig_oidc"
STATE_PATH = "/api/v1/auth/oidc"
STATE_SECONDS = 600
CACHE_SECONDS = 3600
LEEWAY_SECONDS = 60
FAILURE_SECONDS = 30
REFETCH_SECONDS = 60
MAX_BODY = 1024 * 1024
MAX_RETURN_TO = 2000
# asymmetric algorithms only: a symmetric one would let anyone who knows the client secret sign
ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512"]
REGISTRY = JWSRegistry(algorithms=[*ALGORITHMS, "EdDSA"])


class OidcError(Exception):
    """`code` goes to the login page, so it must not carry anything from the provider."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Discovery:
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str | None
    auth_methods: tuple[str, ...]


@dataclass(frozen=True)
class Identity:
    subject: str
    claims: dict[str, Any]
    groups: list[str]
    return_to: str


def safe_return_to(value: str | None) -> str:
    """Only a path on this site: no scheme, no host, and nothing a browser reads as one."""
    if not value or len(value) > MAX_RETURN_TO or not value.startswith("/"):
        return "/"
    if value.startswith("//") or "\\" in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return "/"
    return value


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _allowed_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    return bool(parts.hostname) and (
        parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL_HOSTS)
    )


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


class OidcClient:
    def __init__(
        self,
        settings: Settings,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self._http = httpx2.Client(
            transport=transport, timeout=httpx2.Timeout(10, connect=3), follow_redirects=False
        )
        self._lock = threading.Lock()
        self._discovery: tuple[float, Discovery] | None = None
        self._keys: tuple[float, KeySet] | None = None
        self._keys_fetched = 0.0
        self._failed_until: dict[str, float] = {}
        secret = settings.secret_key.get_secret_value().encode()
        self._seal_key = hashlib.sha256(b"umseitig-oidc-state\0" + secret).digest()

    def _request(
        self, method: str, url: str, refused: str = "unavailable", **kwargs: Any
    ) -> dict[str, Any]:
        """JSON from the provider; `refused` is the code when it answers with an error."""
        body = bytearray()
        try:
            with self._http.stream(method, url, **kwargs) as response:
                if response.status_code != 200:
                    raise OidcError(refused)
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BODY:
                        raise OidcError(refused)
        except httpx2.HTTPError:
            raise OidcError("unavailable") from None
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            raise OidcError(refused)
        return parsed

    def _fetch(self, name: str, fetch: Callable[[], Any]) -> Any:
        """Runs `fetch`, but not again for a while after it failed. Call with the lock held."""
        if self._failed_until.get(name, 0.0) > self.clock():
            raise OidcError("unavailable")
        try:
            return fetch()
        except OidcError:
            self._failed_until[name] = self.clock() + FAILURE_SECONDS
            raise

    def discover(self) -> Discovery:
        with self._lock:
            if self._discovery and self._discovery[0] > self.clock():
                return self._discovery[1]
            found: Discovery = self._fetch("discovery", self._fetch_discovery)
            self._discovery = (self.clock() + CACHE_SECONDS, found)
            return found

    def _fetch_discovery(self) -> Discovery:
        issuer = self.settings.oidc_issuer
        doc = self._request("GET", f"{issuer.rstrip('/')}/.well-known/openid-configuration")
        endpoints = [doc.get(k) for k in ("authorization_endpoint", "token_endpoint", "jwks_uri")]
        userinfo = doc.get("userinfo_endpoint")
        methods = doc.get("token_endpoint_auth_methods_supported")
        if doc.get("issuer") != issuer or not all(_allowed_url(e) for e in endpoints):
            raise OidcError("unavailable")
        if userinfo is not None and not _allowed_url(userinfo):
            raise OidcError("unavailable")
        return Discovery(
            authorization_endpoint=str(endpoints[0]),
            token_endpoint=str(endpoints[1]),
            jwks_uri=str(endpoints[2]),
            userinfo_endpoint=userinfo,
            auth_methods=tuple(_strings(methods)) or ("client_secret_basic",),
        )

    def keys(self, *, refresh: bool = False) -> KeySet:
        """The signing keys. `refresh` asks for new ones, but at most once a minute."""
        uri = self.discover().jwks_uri
        with self._lock:
            if self._keys:
                fresh = self._keys[0] > self.clock()
                recent = self.clock() - self._keys_fetched < REFETCH_SECONDS
                if (fresh and not refresh) or (refresh and recent):
                    return self._keys[1]
            keys: KeySet = self._fetch("keys", lambda: self._fetch_keys(uri))
            self._keys = (self.clock() + CACHE_SECONDS, keys)
            self._keys_fetched = self.clock()
            return keys

    def _fetch_keys(self, uri: str) -> KeySet:
        document = self._request("GET", uri)
        try:
            return KeySet.import_key_set(document)  # type: ignore[arg-type]
        except JoseError, KeyError, TypeError:
            raise OidcError("unavailable") from None

    def seal(self, payload: dict[str, Any]) -> str:
        body = _b64(json.dumps({**payload, "exp": int(self.clock()) + STATE_SECONDS}).encode())
        return f"{body}.{_b64(hmac.digest(self._seal_key, body.encode(), 'sha256'))}"

    def unseal(self, value: str) -> dict[str, Any] | None:
        body, _, signature = value.rpartition(".")
        expected = _b64(hmac.digest(self._seal_key, body.encode(), "sha256"))
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return None
        try:
            payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except ValueError:
            return None
        if not isinstance(payload, dict) or payload.get("exp", 0) <= self.clock():
            return None
        return payload

    def start(self, return_to: str | None) -> tuple[str, str]:
        """The provider's authorization URL and the value of the state cookie."""
        discovery = self.discover()
        state, nonce, verifier = (secrets.token_urlsafe(n) for n in (24, 24, 48))
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.oidc_client_id,
                "redirect_uri": self.settings.oidc_redirect_uri,
                "scope": self.settings.oidc_scopes,
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        joiner = "&" if "?" in discovery.authorization_endpoint else "?"
        cookie = self.seal(
            {
                "state": state,
                "nonce": nonce,
                "verifier": verifier,
                "return_to": safe_return_to(return_to),
            }
        )
        return f"{discovery.authorization_endpoint}{joiner}{query}", cookie

    def finish(self, code: str, state: str, cookie: str | None) -> Identity:
        sealed = self.unseal(cookie) if cookie else None
        known = str(sealed.get("state")).encode() if sealed else b""
        if sealed is None or not hmac.compare_digest(known, state.encode()):
            raise OidcError("invalid_state")
        tokens = self._exchange(code, str(sealed["verifier"]))
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise OidcError("invalid_token")
        claims = self._validate(id_token, str(sealed["nonce"]))
        access_token = tokens.get("access_token")
        return Identity(
            subject=claims["sub"],
            claims=claims,
            groups=self._groups(claims, access_token if isinstance(access_token, str) else None),
            return_to=safe_return_to(sealed.get("return_to")),
        )

    def _exchange(self, code: str, verifier: str) -> dict[str, Any]:
        discovery = self.discover()
        settings = self.settings
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings.oidc_redirect_uri,
            "code_verifier": verifier,
        }
        headers = {"Accept": "application/json"}
        secret = settings.oidc_client_secret.get_secret_value()
        if not secret:
            form["client_id"] = settings.oidc_client_id
        elif "client_secret_basic" in discovery.auth_methods:
            pair = f"{quote_plus(settings.oidc_client_id)}:{quote_plus(secret)}"
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
        elif "client_secret_post" in discovery.auth_methods:
            form |= {"client_id": settings.oidc_client_id, "client_secret": secret}
        else:
            raise OidcError("unavailable")
        return self._request(
            "POST", discovery.token_endpoint, "token_exchange", data=form, headers=headers
        )

    def _decode(self, id_token: str) -> jwt.Token:
        try:
            return jwt.decode(id_token, self.keys(), registry=REGISTRY)
        except InvalidKeyIdError:
            pass  # the provider may have rotated its keys since they were cached
        except JoseError, ValueError:
            raise OidcError("invalid_token") from None
        try:
            return jwt.decode(id_token, self.keys(refresh=True), registry=REGISTRY)
        except JoseError, ValueError:
            raise OidcError("invalid_token") from None

    def _validate(self, id_token: str, nonce: str) -> dict[str, Any]:
        settings = self.settings
        claims = self._decode(id_token).claims
        registry = jwt.JWTClaimsRegistry(
            now=lambda: int(self.clock()),
            leeway=LEEWAY_SECONDS,
            iss={"essential": True, "value": settings.oidc_issuer},
            aud={"essential": True, "value": settings.oidc_client_id},
            exp={"essential": True},
            iat={"essential": True},
            sub={"essential": True},
            nonce={"essential": True, "value": nonce},
        )
        try:
            registry.validate(claims)
        except JoseError:
            raise OidcError("invalid_token") from None
        # with several audiences the party the token was issued to must be named, and be us
        audiences = claims["aud"]
        several = isinstance(audiences, list) and len(audiences) > 1
        authorised = claims.get("azp")
        if not isinstance(claims["sub"], str) or (
            (several or authorised is not None) and authorised != settings.oidc_client_id
        ):
            raise OidcError("invalid_token")
        return claims

    def _groups(self, claims: dict[str, Any], access_token: str | None) -> list[str]:
        settings = self.settings
        if not (
            settings.oidc_admin_groups or settings.oidc_editor_groups or settings.oidc_viewer_groups
        ):
            return []
        value = claims.get(settings.oidc_groups_claim)
        endpoint = self.discover().userinfo_endpoint
        if value is None and endpoint and access_token:
            info = self._request(
                "GET", endpoint, headers={"Authorization": f"Bearer {access_token}"}
            )
            if info.get("sub") != claims["sub"]:
                raise OidcError("invalid_token")
            value = info.get(settings.oidc_groups_claim)
        return _strings(value)
