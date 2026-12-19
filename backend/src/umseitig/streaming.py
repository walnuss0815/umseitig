import threading
from collections.abc import Callable, Iterator
from typing import BinaryIO

import anyio
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


class _Reader:
    """Chunks of a stream. Reads and close share a lock: a read still running in a worker
    thread when the client drops must not be closed under."""

    def __init__(self, chunks: Iterator[bytes], close: Callable[[], None]) -> None:
        self._chunks = chunks
        self._close = close
        self._closed = False
        self._lock = threading.Lock()

    def __iter__(self) -> _Reader:
        return self

    def __next__(self) -> bytes:
        with self._lock:
            if not self._closed and (chunk := next(self._chunks, None)) is not None:
                return chunk
            self._shut()
            raise StopIteration

    def close(self) -> None:
        with self._lock:
            self._shut()

    def _shut(self) -> None:
        if not self._closed:
            self._closed = True
            self._close()


class ClosingResponse(StreamingResponse):
    """Streams an open file (or a chunk iterator plus its `close`) and closes it when the
    response ends, also when the client drops: Starlette then runs no background task and
    never closes the iterator."""

    def __init__(
        self,
        source: BinaryIO | Iterator[bytes],
        *,
        close: Callable[[], None] | None = None,
        **kwargs: object,
    ) -> None:
        if close is None:  # a file: it is an iterator too, so `close` tells the two apart
            chunks, shut = iter(lambda: source.read(1 << 16), b""), source.close  # type: ignore[union-attr]
        else:
            chunks, shut = source, close
        self._reader = _Reader(chunks, shut)
        super().__init__(self._reader, **kwargs)  # type: ignore[arg-type]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self._reader.close)
