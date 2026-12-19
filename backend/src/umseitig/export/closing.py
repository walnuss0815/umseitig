import threading
from collections.abc import Callable, Iterator
from typing import Any

import anyio
from anyio import to_thread
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


class _Locked:
    """Hands out chunks and closes under one lock: a close waits for a running `next`."""

    def __init__(self, stream: Iterator[bytes], close: Callable[[], None]) -> None:
        self.stream, self.close, self.lock = stream, close, threading.Lock()

    def __iter__(self) -> _Locked:
        return self

    def __next__(self) -> bytes:
        with self.lock:
            return next(self.stream)

    def shut(self) -> None:
        with self.lock:
            self.close()


class ClosingResponse(StreamingResponse):
    """Closes the stream when the response ends, also when the client left.

    Starlette runs no background task and closes no iterator after a dropped connection, so
    whatever the stream holds (a slot, a file) would stay until the garbage collector comes.
    """

    def __init__(
        self, stream: Iterator[bytes], *, close: Callable[[], None], **kwargs: Any
    ) -> None:
        self.locked = _Locked(stream, close)
        super().__init__(self.locked, **kwargs)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await to_thread.run_sync(self.locked.shut)
