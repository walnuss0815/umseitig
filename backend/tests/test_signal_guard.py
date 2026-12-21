import signal
from types import FrameType

leaked: list[object] = []


def _leaky_handler(signum: int, frame: FrameType | None) -> None:
    raise AssertionError("unreachable")


def test_a_test_may_install_a_sigterm_handler() -> None:
    leaked.append(signal.getsignal(signal.SIGTERM))
    signal.signal(signal.SIGTERM, _leaky_handler)
    assert signal.getsignal(signal.SIGTERM) is _leaky_handler


def test_the_next_test_gets_the_previous_sigterm_handler_back() -> None:
    assert leaked, "runs after the test that installs the handler"
    assert signal.getsignal(signal.SIGTERM) is not _leaky_handler
    assert signal.getsignal(signal.SIGTERM) == leaked[0]
