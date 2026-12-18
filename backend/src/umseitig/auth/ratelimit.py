# shortcut: per-process counter, move to the database when app instances are scaled out in M7
import threading
import time
from collections.abc import Callable

MAX_KEYS = 10_000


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
