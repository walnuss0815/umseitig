import threading
from typing import BinaryIO

import anyio
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


class _Reader:
    """Chunks of an open file. Reads and close share a lock: a read still running in a worker
    thread when the client drops must not be closed under."""

    def __init__(self, file: BinaryIO) -> None:
        self._file = file
        self._lock = threading.Lock()

    def __iter__(self) -> _Reader:
        return self

    def __next__(self) -> bytes:
        with self._lock:
            if self._file.closed or not (chunk := self._file.read(1 << 16)):
                self._file.close()
                raise StopIteration
            return chunk

    def close(self) -> None:
        with self._lock:
            self._file.close()


class ClosingResponse(StreamingResponse):
    """Streams an open file and closes it when the response ends, also when the client drops:
    Starlette then runs no background task and never closes the iterator."""

    def __init__(self, file: BinaryIO, **kwargs: object) -> None:
        self._reader = _Reader(file)
        super().__init__(self._reader, **kwargs)  # type: ignore[arg-type]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self._reader.close)
