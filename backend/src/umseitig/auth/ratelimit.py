# shortcut: per-process counter, so attempts multiply by the number of server replicas and a block
# on one replica does not hold on another; count failures in the database if that ever matters
import math
import threading
import time
from collections.abc import Callable

from fastapi import HTTPException, Request

MAX_KEYS = 10_000


def password_keys(request: Request, username: str) -> list[str]:
    # the user key includes the address, so a stranger guessing wrong cannot block the owner
    ip = request.client.host if request.client else "unknown"
    return [f"user:{username}@{ip}", f"ip:{ip}"]


def check_blocked(request: Request, keys: list[str]) -> None:
    wait = request.app.state.login_limiter.retry_after(keys)
    if wait is not None:
        raise HTTPException(
            status_code=429, detail="rate_limited", headers={"Retry-After": str(math.ceil(wait))}
        )


class LoginLimiter:
    def __init__(
        self,
        threshold: int = 5,
        base: float = 1.0,
        cap: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = threshold
        self.base = base
        self.cap = cap
        self.clock = clock
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._blocked_until: dict[str, float] = {}

    def retry_after(self, keys: list[str]) -> float | None:
        now = self.clock()
        with self._lock:
            wait = max((self._blocked_until.get(k, 0.0) - now for k in keys), default=0.0)
        return wait if wait > 0 else None

    def failed(self, keys: list[str]) -> None:
        now = self.clock()
        with self._lock:
            if len(self._failures) > MAX_KEYS:
                self._prune(now)
            for key in keys:
                count = self._failures.get(key, 0) + 1
                self._failures[key] = count
                if count >= self.threshold:
                    delay = min(self.cap, self.base * 2 ** (count - self.threshold))
                    self._blocked_until[key] = now + delay

    def succeeded(self, keys: list[str]) -> None:
        with self._lock:
            self._forget(keys)

    def _forget(self, keys: list[str]) -> None:
        for key in keys:
            self._failures.pop(key, None)
            self._blocked_until.pop(key, None)

    def _prune(self, now: float) -> None:
        self._forget([k for k in self._failures if self._blocked_until.get(k, 0.0) <= now])
