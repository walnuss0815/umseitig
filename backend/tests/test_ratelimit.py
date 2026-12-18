from umseitig.auth.ratelimit import LoginLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_blocks_after_threshold_and_doubles() -> None:
    limiter = LoginLimiter(clock=FakeClock())
    keys = ["user:alice", "ip:1.2.3.4"]
    for _ in range(4):
        limiter.failed(keys)
        assert limiter.retry_after(keys) is None
    limiter.failed(keys)
    assert limiter.retry_after(keys) == 1.0
    limiter.failed(keys)
    assert limiter.retry_after(keys) == 2.0
    for _ in range(20):
        limiter.failed(keys)
    assert limiter.retry_after(keys) == 30.0


def test_block_expires_with_time() -> None:
    clock = FakeClock()
    limiter = LoginLimiter(clock=clock)
    for _ in range(5):
        limiter.failed(["user:alice"])
    wait = limiter.retry_after(["user:alice"])
    assert wait == 1.0
    clock.now += wait
    assert limiter.retry_after(["user:alice"]) is None


def test_succeeded_resets() -> None:
    limiter = LoginLimiter(clock=FakeClock())
    for _ in range(6):
        limiter.failed(["user:alice"])
    limiter.succeeded(["user:alice"])
    assert limiter.retry_after(["user:alice"]) is None
    limiter.failed(["user:alice"])
    assert limiter.retry_after(["user:alice"]) is None


def test_keys_are_independent() -> None:
    limiter = LoginLimiter(clock=FakeClock())
    for _ in range(5):
        limiter.failed(["user:alice"])
    assert limiter.retry_after(["user:bob"]) is None
    assert limiter.retry_after(["user:bob", "user:alice"]) == 1.0
