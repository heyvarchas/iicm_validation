import threading
import time


class RateLimiter:
    """Thread-safe minimum-interval rate limiter for outbound API calls."""

    def __init__(self, requests_per_second: float) -> None:
        self.requests_per_second = max(requests_per_second, 0.05)
        self._min_interval = 1.0 / self.requests_per_second
        self._lock = threading.Lock()
        self._last_call = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
