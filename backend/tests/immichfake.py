import json
import re
import ssl
import threading
from collections.abc import Callable
from typing import Any

import httpx2

KEY = "secret-key"
ALL = ["all"]


class FakeImmich:
    """The parts of the Immich API an export uses, as v3.4 and v4.0 answer them."""

    def __init__(self, major: int = 4) -> None:
        self.major = major
        self.key = KEY
        self.permissions: list[str] = list(ALL)
        self.down = False
        self.tls_broken = False
        self.lose_next_upload_response = False
        self.before: Callable[[httpx2.Request], httpx2.Response | None] | None = None
        self.assets: dict[str, dict[str, Any]] = {}  # by SHA-1, as Immich dedupes
        self.albums: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.requests: list[httpx2.Request] = []
        self._lock = threading.RLock()

    def count(self, method: str, path: str) -> int:
        return sum(1 for call in self.calls if call == (method, path))

    def add_album(self, name: str, *, owned: bool = True, description: str = "") -> str:
        album_id = f"album-{len(self.albums) + 1}"
        self.albums[album_id] = {
            "name": name,
            "owned": owned,
            "description": description,
            "assets": [],
        }
        return album_id

    @staticmethod
    def json(status: int, body: Any) -> httpx2.Response:
        return httpx2.Response(status, json=body)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        with self._lock:  # the lanes of one batch call from several threads
            return self._handle(request)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        self.requests.append(request)
        if self.down:
            raise httpx2.ConnectError("refused", request=request)
        if self.tls_broken:
            error = httpx2.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]", request=request)
            raise error from ssl.SSLCertVerificationError("self-signed certificate")
        if path == "/api/server/version":
            return self.json(
                200, {"major": self.major, "minor": 4 if self.major == 3 else 0, "patch": 2}
            )
        if request.headers.get("x-api-key") != self.key:
            return self.json(401, {"message": "Invalid API key", "statusCode": 401})
        if self.before and (early := self.before(request)) is not None:
            return early
        if (request.method, path) == ("GET", "/api/api-keys/me"):
            return self.json(200, {"id": "k1", "name": "umseitig", "permissions": self.permissions})
        if (request.method, path) == ("GET", "/api/albums"):
            return self.list_albums(request)
        if (request.method, path) == ("POST", "/api/albums"):
            return self.create_album(request)
        if request.method == "PUT" and (match := re.fullmatch(r"/api/albums/([^/]+)/assets", path)):
            return self.add_to_album(request, match[1])
        if request.method == "PATCH" and (match := re.fullmatch(r"/api/albums/([^/]+)", path)):
            return self.update_album(request, match[1])
        if (request.method, path) == ("POST", "/api/assets"):
            return self.upload(request)
        if (request.method, path) == ("POST", "/api/assets/bulk-upload-check"):
            return self.bulk_check(request)
        return self.json(404, {"message": "Cannot " + request.method})

    def list_albums(self, request: httpx2.Request) -> httpx2.Response:
        query = request.url.params
        found = [
            {"id": album_id, "albumName": album["name"], "description": album["description"]}
            for album_id, album in self.albums.items()
            if album["name"] == query.get("name")
            and (album["owned"] or query.get("isOwned") != "true")
        ]
        return self.json(200, found)

    def create_album(self, request: httpx2.Request) -> httpx2.Response:
        assert request.headers["content-type"].startswith("application/json")
        body = json.loads(request.content)
        album_id = self.add_album(body["albumName"], description=body.get("description", ""))
        album = self.albums[album_id]
        return self.json(
            201, {"id": album_id, "albumName": album["name"], "description": album["description"]}
        )

    def update_album(self, request: httpx2.Request, album_id: str) -> httpx2.Response:
        assert request.headers["content-type"].startswith("application/json")
        album = self.albums.get(album_id)
        if album is None:
            return self.json(400, {"message": "Not found or no album.update access"})
        album["description"] = json.loads(request.content).get("description", album["description"])
        return self.json(
            200, {"id": album_id, "albumName": album["name"], "description": album["description"]}
        )

    def add_to_album(self, request: httpx2.Request, album_id: str) -> httpx2.Response:
        assert request.headers["content-type"].startswith("application/json")
        album = self.albums.get(album_id)
        if album is None:
            return self.json(400, {"message": "Not found or no album.read access"})
        results = []
        for asset_id in json.loads(request.content)["ids"]:
            if asset_id in album["assets"]:
                results.append({"id": asset_id, "success": False, "error": "duplicate"})
            else:
                album["assets"].append(asset_id)
                results.append({"id": asset_id, "success": True})
        return self.json(200, results)

    def bulk_check(self, request: httpx2.Request) -> httpx2.Response:
        assert request.headers["content-type"].startswith("application/json")
        results: list[dict[str, Any]] = []
        for wanted in json.loads(request.content)["assets"]:
            known = self.assets.get(wanted["checksum"])
            if known:
                results.append(
                    {
                        "id": wanted["id"],
                        "action": "reject",
                        "reason": "duplicate",
                        "assetId": known["id"],
                        "isTrashed": known["trashed"],
                    }
                )
            else:
                results.append({"id": wanted["id"], "action": "accept"})
        return self.json(200, {"results": results})

    def upload(self, request: httpx2.Request) -> httpx2.Response:
        checksum = request.headers.get("x-immich-checksum")
        known = self.assets.get(checksum or "")
        if known:
            return self.json(200, {"id": known["id"], "status": "duplicate"})
        fields = multipart(request)
        name, data = fields["assetData"]
        if not name or not name.endswith(".jpg") or "fileCreatedAt" not in fields:
            return self.json(400, {"message": "Bad Request"})
        asset = {
            "id": f"asset-{len(self.assets) + 1}",
            "bytes": data,
            "file_name": name,
            "created_at": fields["fileCreatedAt"][1].decode(),
            "modified_at": fields["fileModifiedAt"][1].decode(),
            "filename_field": fields["filename"][1].decode() if "filename" in fields else None,
            "checksum": checksum,
            "trashed": False,
        }
        self.assets[checksum or str(asset["id"])] = asset
        if self.lose_next_upload_response:
            self.lose_next_upload_response = False
            raise httpx2.ReadError("connection reset", request=request)
        return self.json(201, {"id": asset["id"], "status": "created"})


def multipart(request: httpx2.Request) -> dict[str, tuple[str | None, bytes]]:
    """The fields of a multipart body as name -> (file name, bytes)."""
    boundary = re.search(r"boundary=([^;]+)", request.headers["content-type"])
    assert boundary
    delimiter = b"--" + boundary[1].strip('"').encode()
    fields: dict[str, tuple[str | None, bytes]] = {}
    for part in request.read().split(delimiter)[1:-1]:
        head, _, body = part.partition(b"\r\n\r\n")
        text = head.decode()
        name = re.search(r'name="([^"]*)"', text)
        file_name = re.search(r'filename="([^"]*)"', text)
        assert name
        fields[name[1]] = (file_name[1] if file_name else None, body.removesuffix(b"\r\n"))
    return fields
