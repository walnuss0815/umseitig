import gc
import os
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.test_photos_api import seed
from umseitig.config import Settings
from umseitig.models import PhotoSide
from umseitig.storage.previews import preview_relpaths
from umseitig.streaming import ClosingResponse

pytestmark = pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="needs /proc")


def open_files(path: Path) -> list[str]:
    found = []
    for fd in Path("/proc/self/fd").iterdir():
        with suppress(OSError):
            if os.readlink(fd) == str(path):
                found.append(fd.name)
    return found


@pytest.fixture
def no_gc() -> Iterator[None]:
    gc.disable()
    yield
    gc.enable()


def test_a_dropped_download_closes_the_file(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    settings: Settings,
    no_gc: None,
) -> None:
    login_as("viewer")
    photo = seed(db)
    front = db.query(PhotoSide).filter_by(photo_id=photo.id).one()
    path = settings.data_dir / preview_relpaths(front.id, 0)["full"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 500_000)
    cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": f"/api/v1/photos/{photo.id}/download",
        "raw_path": b"",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"cookie", cookie.encode())],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 443),
    }
    started: list[int] = []

    async def receive() -> dict[str, Any]:
        await anyio.sleep_forever()
        raise AssertionError

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            started.append(message["status"])
        else:
            raise OSError("client went away")

    async def call() -> None:
        with suppress(Exception):
            await client.app(scope, receive, send)  # type: ignore[arg-type]

    anyio.run(call)
    assert started == [200]
    assert open_files(path) == []


def test_a_chunk_stream_is_closed_when_the_client_drops() -> None:
    closed: list[bool] = []

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body":
            raise OSError("client went away")

    async def receive() -> dict[str, Any]:
        await anyio.sleep_forever()
        raise AssertionError

    async def call() -> None:
        response = ClosingResponse(iter([b"a", b"", b"c"]), close=lambda: closed.append(True))
        with suppress(Exception):
            await response({"type": "http", "asgi": {"version": "3.0"}}, receive, send)  # type: ignore[arg-type]

    anyio.run(call)
    assert closed == [True]  # closed once, although the stream was not read to the end


def test_an_empty_chunk_does_not_end_a_chunk_stream() -> None:
    body = b"".join(ClosingResponse(iter([b"a", b"", b"c"]), close=lambda: None)._reader)  # noqa: SLF001
    assert body == b"ac"
