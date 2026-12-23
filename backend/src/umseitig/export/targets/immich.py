import datetime as dt
import re
import ssl
from typing import Any

import httpx2

from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.export.build import BuiltFile
from umseitig.export.errors import ExportError
from umseitig.export.targets.base import CheckResult, SendResult, TargetError, TargetUnreachable
from umseitig.models import ExportItem, ExportTarget, Photo

SUPPORTED_MAJORS = (3, 4)
REQUIRED_PERMISSIONS = (
    "asset.upload",
    "album.read",
    "album.create",
    "album.update",
    "albumAsset.create",
)
DATE_UNKNOWN = {"de": "Datum unbekannt", "en": "date unknown"}
TIMEOUT = httpx2.Timeout(30.0, read=300.0)  # Immich may think a while about a large upload


def upload_date(photo: Photo) -> str:
    """The `fileCreatedAt` and `fileModifiedAt` of an upload; undated photos use the scan date."""
    when = photo.date_value or photo.scanned_at
    return when.replace(tzinfo=when.tzinfo or dt.UTC).isoformat()


def date_unknown(photo: Photo, language: str) -> tuple[str, ...]:
    """The tag an undated photo gets in Immich."""
    return (DATE_UNKNOWN.get(language, DATE_UNKNOWN["en"]),) if photo.date_value is None else ()


def _is_tls(error: BaseException | None) -> bool:
    while error is not None:
        if isinstance(error, ssl.SSLError):
            return True
        error = error.__cause__ or error.__context__
    return False


class ImmichTarget:
    """Sends photos to an Immich server (major versions 3 and 4) with an API key.

    Immich dedupes by checksum, so a photo is uploaded with its SHA-1 in `x-immich-checksum`: an
    upload that is repeated after a crash answers `duplicate` and creates no second copy.
    An item is `sent` once the asset exists; the album step is separate and can be repeated.
    """

    def __init__(
        self,
        settings: Settings,
        target: ExportTarget,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self.url = str(target.settings.get("url", "")).rstrip("/").removesuffix("/api")
        if target.secret is None:
            raise TargetUnreachable("immich_key_missing")
        self._key = secrets.decrypt(settings, target.secret)
        self._transport = transport
        self._client: httpx2.Client | None = None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # --- HTTP ---------------------------------------------------------------------------------

    def _request(
        self, method: str, path: str, *, asset: bool = False, **options: Any
    ) -> httpx2.Response:
        """One request. A server that cannot be reached or a key that is refused raises
        TargetUnreachable; `asset` marks a call about one photo, whose 5xx counts as a try of it."""
        try:
            if self._client is None:  # one client keeps its connection for the whole batch
                self._client = httpx2.Client(
                    base_url=self.url,
                    headers={"x-api-key": self._key, "accept": "application/json"},
                    timeout=TIMEOUT,
                    transport=self._transport,
                )
            response = self._client.request(method, path, **options)
        except httpx2.InvalidURL as error:
            raise TargetUnreachable("immich_url_invalid") from error
        except httpx2.HTTPError as error:
            if _is_tls(error):
                raise TargetUnreachable("immich_tls_failed") from None
            # the type only: a message may carry the address
            raise TargetUnreachable("immich_unreachable", type(error).__name__) from None
        status = response.status_code
        if status == 401:
            raise TargetUnreachable("immich_key_rejected", key=True)
        if status == 403:  # the key is known but may not do this: a matter of this photo only
            raise TargetError("immich_forbidden")
        if status == 429 or status >= 500:
            code = "immich_busy" if status == 429 else "immich_server_error"
            raise TargetUnreachable(code, counts=asset)
        if status >= 400:
            raise TargetError(f"immich_http_{status}")
        return response

    def _json(self, method: str, path: str, *, asset: bool = False, **options: Any) -> Any:
        try:
            return self._request(method, path, asset=asset, **options).json()
        except ValueError:
            raise TargetError("immich_bad_response") from None

    def _check_call(self, method: str, path: str) -> dict[str, Any]:
        """A call of `check`: any failure means this is not a usable Immich yet."""
        try:
            body = self._json(method, path)
        except TargetError as error:
            raise TargetUnreachable(error.code) from None
        if not isinstance(body, dict):
            raise TargetUnreachable("immich_bad_response")
        return body

    # --- checks -------------------------------------------------------------------------------

    def _version(self) -> str:
        body = self._check_call("GET", "/api/server/version")
        parts = [body.get(name) for name in ("major", "minor", "patch")]
        if not all(isinstance(p, int) for p in parts):
            raise TargetUnreachable("immich_bad_response")
        version = ".".join(map(str, parts))
        if parts[0] not in SUPPORTED_MAJORS:
            raise TargetUnreachable("immich_version_unsupported", version)
        return version

    def _permissions(self) -> list[str]:
        found = self._check_call("GET", "/api/api-keys/me").get("permissions")
        if not isinstance(found, list):
            raise TargetUnreachable("immich_bad_response")
        return [str(p) for p in found]

    def check(self) -> None:
        self._version()
        self._permissions()  # the key must be accepted before the first photo is built

    def test(self) -> CheckResult:
        """The "test connection" button: version, key and what the key may do."""
        version = None
        try:
            version = self._version()
            granted = self._permissions()
        except TargetUnreachable as error:
            return CheckResult(ok=False, version=version, error=error.code)
        missing = [] if "all" in granted else [p for p in REQUIRED_PERMISSIONS if p not in granted]
        return CheckResult(ok=not missing, version=version, missing_permissions=missing)

    # --- sending ------------------------------------------------------------------------------

    def extra_tags(self, photo: Photo, language: str) -> tuple[str, ...]:
        return date_unknown(photo, language)

    def prepare_album(self, name: str, description: str | None = None) -> str:
        """The id of the own album called exactly `name`; created when there is none.

        A set `description` is written when it differs from the album's; None never clears it."""
        found = self._json("GET", "/api/albums", params={"name": name, "isOwned": "true"})
        for album in found if isinstance(found, list) else []:
            if isinstance(album, dict) and album.get("albumName") == name and album.get("id"):
                if description and album.get("description", "") != description:
                    self._json(
                        "PATCH", f"/api/albums/{album['id']}", json={"description": description}
                    )
                return str(album["id"])
        body = {"albumName": name, **({"description": description} if description else {})}
        created = self._json("POST", "/api/albums", json=body)
        if not isinstance(created, dict) or not created.get("id"):
            raise TargetError("immich_bad_response")
        return str(created["id"])

    def send(
        self,
        built: BuiltFile | None,
        item: ExportItem,
        album: str | None,
        photo: Photo,
    ) -> SendResult:
        if built is None:  # the asset exists already, only the album is left
            if album is None or not item.remote_id:
                raise TargetError("nothing_to_send")
            self._add_to_album(album, item.remote_id)
            return SendResult("done", item.remote_id)
        found = self._known_asset(built)
        asset_id, created = (found, False) if found else self._upload(built, item, photo)
        if album is None:  # a photo without an album is done once Immich has it
            return SendResult("done" if created else "already_there", asset_id)
        if created:
            return SendResult("sent", asset_id)  # saved by the caller, then the album step runs
        # a duplicate may have been uploaded by a try that died before the album step
        self._add_to_album(album, asset_id)
        return SendResult("already_there", asset_id)

    def _known_asset(self, built: BuiltFile) -> str | None:
        """The id of the asset Immich has for this file, so that it is not sent again.

        A try of this item that died after the upload may have sent other bytes (the rebuild is
        not byte-identical), so its checksum is asked about too. The current build in Immich's
        trash is not there for the user: the item fails until it is restored or deleted for good
        (Immich would answer an upload with the trashed asset's id). An earlier build in the trash
        is ignored: the current one is uploaded as usual.
        """
        current = built.path.name
        wanted = [{"id": current, "checksum": built.sha1}]
        for number, checksum in enumerate(built.earlier_sha1):
            wanted.append({"id": f"earlier{number}", "checksum": checksum})
        try:
            body = self._json(
                "POST", "/api/assets/bulk-upload-check", asset=True, json={"assets": wanted}
            )
        except TargetError:
            return None  # the upload itself dedupes by checksum, this only saves the transfer
        found = None
        for result in body.get("results", []) if isinstance(body, dict) else []:
            if isinstance(result, dict) and result.get("action") == "reject":
                if result.get("reason") == "duplicate" and result.get("assetId"):
                    if result.get("isTrashed"):
                        if result.get("id") == current:
                            raise TargetError("immich_in_trash")
                        continue
                    found = found or str(result["assetId"])
        return found

    def _upload(self, built: BuiltFile, item: ExportItem, photo: Photo) -> tuple[str, bool]:
        name = item.file_name or ""
        if not name.lower().endswith(".jpg"):
            name = built.path.name
        stamp = upload_date(photo)
        with built.path.open("rb") as file:
            body = self._json(
                "POST",
                "/api/assets",
                asset=True,
                headers={"x-immich-checksum": built.sha1},
                data={"fileCreatedAt": stamp, "fileModifiedAt": stamp, "filename": name},
                files={"assetData": (name, file, "image/jpeg")},
            )
        status = body.get("status") if isinstance(body, dict) else None
        if status not in ("created", "duplicate") or not body.get("id"):
            raise TargetError("immich_bad_response")
        return str(body["id"]), status == "created"

    def _add_to_album(self, album: str, asset_id: str) -> None:
        results = self._json(
            "PUT", f"/api/albums/{album}/assets", asset=True, json={"ids": [asset_id]}
        )
        if not isinstance(results, list):
            raise TargetError("immich_bad_response")
        for result in results:
            if isinstance(result, dict) and result.get("id") == asset_id:
                if result.get("success") or result.get("error") == "duplicate":
                    return  # already in the album is as good as added
                reason = re.sub(r"\W", "_", str(result.get("error")))[:40]
                raise TargetError(f"immich_album_{reason}")
        raise TargetError("immich_bad_response")

    def describe_error(self, error: Exception) -> str:
        if isinstance(error, ExportError | TargetError):
            return error.code
        if isinstance(error, OSError):
            return "file_read_failed"
        return "unexpected_error"
