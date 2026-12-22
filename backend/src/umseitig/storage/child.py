import multiprocessing
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from PIL import Image


class UnreadableFile(Exception):
    """The file cannot be read; the message is the reason, in English."""


class DecodeTimeout(RuntimeError):
    """The decoder child did not answer in time."""


def _child(conn: Connection, func: Callable[..., Any], *args: Any) -> None:
    try:
        try:
            conn.send(("ok", func(*args)))
        except Exception as error:
            conn.send(("error", type(error).__name__, str(error)))
    except BrokenPipeError, ConnectionResetError:
        pass  # the parent is gone, nobody wants the result
    finally:
        conn.close()


def run_in_child[T](func: Callable[..., T], *args: Any, timeout: float = 300) -> T:
    # A fresh process per call returns decoder memory to the OS. A plain Process and Pipe
    # need no semaphore, so no /dev/shm. func, args and the result must be picklable.
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_child, args=(sender, func, *args))
    process.start()
    sender.close()
    timed_out = False
    try:
        try:
            if receiver.poll(timeout):
                result = receiver.recv()
            else:
                timed_out, result = True, None
        except EOFError:
            result = None
    finally:
        receiver.close()
        if timed_out:
            process.kill()
        process.join()
    if timed_out:
        raise DecodeTimeout("decoding timed out")
    if result is None:
        raise RuntimeError(f"child process died without a result (exit code {process.exitcode})")
    if result[0] == "error":
        _, name, message = result
        if name == "DecompressionBombError":
            raise Image.DecompressionBombError(message)
        if name == "UnreadableFile":
            raise UnreadableFile(message)
        raise RuntimeError(f"{name}: {message}")
    return result[1]  # type: ignore[no-any-return]
