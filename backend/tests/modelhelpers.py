import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid7

import httpx2
from PIL import Image
from sqlalchemy.orm import Session

from umseitig.ai import vision
from umseitig.config import Settings
from umseitig.models import AiReader, Photo, PhotoSide, SourceFile
from umseitig.storage.originals import store_original

URL = "http://models:8080/v1"
MODEL = "gemma-4-E4B"
BACK_ANSWER = {"text": "Opa im Garten\n14.6.74", "date": "14.6.74", "names": ["Opa"], "places": []}
VISION_ANSWER = " ".join(vision.WORDS)


class FakeModel:
    """A model server in a MockTransport: llama.cpp's routes, with switches for what goes wrong."""

    def __init__(self, models: tuple[str, ...] = (MODEL,)) -> None:
        self.models = [{"id": m, "object": "model", "owned_by": "llamacpp"} for m in models]
        self.online = True
        self.chat_status = 200
        self.health_status = 200
        self.events: str | None = None
        self.answers: list[str] = []
        self.chats: list[dict[str, Any]] = []
        self.paths: list[str] = []
        self.keys: list[str | None] = []
        self.timeouts: list[dict[str, Any]] = []
        self.attempts = 0
        # runs when a chat request arrives, to change things while the server is thinking
        self.on_chat: Callable[[], None] | None = None

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.attempts += 1
        if not self.online:
            raise httpx2.ConnectError("offline", request=request)
        self.paths.append(request.url.path)
        self.timeouts.append(request.extensions.get("timeout", {}))
        self.keys.append(request.headers.get("authorization"))
        path = request.url.path
        if path.endswith("/v1/models"):
            return httpx2.Response(200, json={"object": "list", "data": self.models})
        if path == "/health":
            return httpx2.Response(self.health_status, json={"status": "ok"})
        if path == "/models/sse":
            if self.events is None:
                return httpx2.Response(404)
            return httpx2.Response(
                200, text=self.events, headers={"content-type": "text/event-stream"}
            )
        if path.endswith("/chat/completions"):
            body = json.loads(request.content)
            self.chats.append(body)
            if self.on_chat is not None:
                self.on_chat()
            if self.chat_status != 200:
                return httpx2.Response(self.chat_status, json={"error": {"message": "loading"}})
            answer = self.answers.pop(0) if self.answers else json.dumps(BACK_ANSWER)
            reply = {"choices": [{"message": {"content": answer}, "finish_reason": "stop"}]}
            return httpx2.Response(200, json=reply)
        return httpx2.Response(404)

    @property
    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)


def add_reader(db: Session, slot: str = "reader_1", **fields: Any) -> AiReader:
    values: dict[str, Any] = {"url": URL, "model": MODEL, "enabled": True} | fields
    reader = AiReader(slot=slot, **values)
    db.add(reader)
    db.commit()
    return reader


def add_side(
    db: Session,
    settings: Settings,
    kind: str,
    photo: Photo | None,
    *,
    size: tuple[int, int] = (800, 600),
    **fields: Any,
) -> PhotoSide:
    folder: Path = settings.data_dir / "src"
    folder.mkdir(exist_ok=True)
    path = folder / f"{uuid7()}.jpg"
    Image.new("RGB", size, (200, 180, 160)).save(path, quality=90)
    stored = store_original(settings.data_dir, path, max_bytes=1 << 30)
    file = SourceFile(
        channel="upload",
        original_name=path.name,
        state="imported",
        sha256=stored.sha256,
        stored_relpath=stored.relpath,
        media_type="image/jpeg",
    )
    db.add(file)
    db.flush()
    side = PhotoSide(
        source_file_id=file.id,
        page_index=0,
        kind=kind,
        photo_id=photo.id if photo else None,
        width=size[0],
        height=size[1],
        **fields,
    )
    db.add(side)
    db.flush()
    return side


def add_photo(
    db: Session, settings: Settings, *, visible: bool = True, **sizes: tuple[int, int]
) -> tuple[Photo, PhotoSide, PhotoSide]:
    photo = Photo(visible=visible)
    db.add(photo)
    db.flush()
    front = add_side(db, settings, "front", photo, **sizes)
    back = add_side(db, settings, "back", photo, **sizes)
    db.commit()
    return photo, front, back
