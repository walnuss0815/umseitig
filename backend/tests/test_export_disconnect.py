import asyncio
import contextlib
import gc
import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.exporthelpers import make_image, seed_photo
from tests.test_export_zip import URL, payload, tmp_files
from umseitig.config import Settings
from umseitig.export import archive
from umseitig.export.build import BuiltFile, ExportPlan
from umseitig.models import Photo

pytestmark = pytest.mark.skipif(not Path("/proc/self/fd").exists(), reason="reads /proc")


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


@pytest.fixture
def no_gc() -> Iterator[None]:
    """A dropped stream must be closed by the response, not by luck of the garbage collector."""
    gc.collect()
    gc.disable()
    yield
    gc.enable()


def open_exports() -> list[str]:
    found = []
    for fd in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):
            target = os.readlink(f"/proc/self/fd/{fd}")
            if "/export-" in target:
                found.append(target)
    return found


def call(
    api: TestClient, method: str, path: str, body: bytes, spec: str, drop_at: int
) -> tuple[list[BaseException], int]:
    """Runs the app like a server whose client leaves while the body is sent.

    Returns the errors the app raised (kept alive, as a log handler would) and the body messages.
    """
    cookie = "; ".join(f"{c.name}={c.value}" for c in api.cookies.jar)
    headers = [
        (b"host", b"testserver"),
        (b"cookie", cookie.encode()),
        (b"sec-fetch-site", b"same-origin"),
        (b"content-type", b"application/x-www-form-urlencoded"),
        (b"content-length", str(len(body)).encode()),
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("testclient", 50000),
        "server": ("testserver", 443),
    }
    sent = {"bodies": 0}
    raised: list[BaseException] = []

    async def receive() -> dict[str, Any]:
        if not sent.get("read"):
            sent["read"] = 1
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.Event().wait()  # the client never says goodbye on its own
        raise AssertionError

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body":
            sent["bodies"] += 1
            if sent["bodies"] == drop_at:
                raise OSError("client gone")

    async def run() -> None:
        try:
            await api.app(scope, receive, send)  # type: ignore[arg-type]
        except Exception as error:
            raised.append(error)

    asyncio.run(run())
    return raised, sent["bodies"]


@pytest.mark.parametrize("spec", ["2.3", "2.4"])
def test_dropped_zip_download_releases_the_slot_and_the_temp_file(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_gc: None,
    spec: str,
) -> None:
    ids = [
        seed_photo(db, settings, make_image(tmp_path / f"{n}.jpg", (200 + n, 100))).id
        for n in range(2)
    ]

    def build(_: Settings, __: ExportPlan) -> BuiltFile:
        folder = settings.data_dir / "tmp"
        folder.mkdir(exist_ok=True)
        path = folder / f"fake-{uuid.uuid4()}.jpg"
        path.write_bytes(bytes(300_000))
        return BuiltFile(path, "", "", 300_000)

    monkeypatch.setattr(archive, "build_planned", build)
    form = "payload=" + payload(*ids)["payload"]

    kept, bodies = call(api, "POST", URL, form.encode(), spec, drop_at=2)

    assert bodies == 2  # it was cut in the middle of a photo
    assert kept
    assert archive.ZIPS.acquire(blocking=False), "the slot is still held"
    archive.ZIPS.release()
    assert tmp_files(settings) == []


@pytest.mark.parametrize("spec", ["2.3", "2.4"])
def test_dropped_single_download_closes_its_file(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    no_gc: None,
    spec: str,
) -> None:
    photo: Photo = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    before = open_exports()

    kept, bodies = call(api, "GET", f"/api/v1/photos/{photo.id}/export", b"", spec, drop_at=1)

    assert bodies == 1
    assert kept
    assert open_exports() == before
    assert tmp_files(settings) == []
