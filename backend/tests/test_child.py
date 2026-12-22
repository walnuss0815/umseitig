import multiprocessing
import os
import time
from pathlib import Path

import pytest

from umseitig.storage.child import _child, run_in_child


def sleep_forever(pid_file: str) -> None:
    Path(pid_file).write_text(str(os.getpid()))
    time.sleep(600)


def test_child_that_takes_too_long_is_killed(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="decoding timed out"):
        run_in_child(sleep_forever, str(pid_file), timeout=3)
    assert time.monotonic() - started < 30
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_child_whose_parent_is_gone_ends_quietly() -> None:
    receiver, sender = multiprocessing.Pipe(duplex=False)
    receiver.close()
    _child(sender, str, 1)
    assert sender.closed
