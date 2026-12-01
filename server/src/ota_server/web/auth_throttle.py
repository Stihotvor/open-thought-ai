"""Login failure throttle: per-IP and global locks (admin login rules 2, 9)."""

import threading
from collections import deque
from collections.abc import Callable

IP_FAILS, IP_WINDOW, IP_LOCK = 5, 300.0, 900.0
GLOBAL_FAILS, GLOBAL_WINDOW, GLOBAL_LOCK = 20, 900.0, 900.0
MAX_IPS = 1024


class _Bucket:
    """Failure times inside a window, plus the end of the current lock."""

    def __init__(self) -> None:
        self.times: deque[float] = deque()
        self.locked_until = 0.0
        self.last = 0.0

    def remaining(self, now: float) -> float:
        return max(0.0, self.locked_until - now)

    def fail(self, now: float, limit: int, window: float, lock: float) -> bool:
        """Record a failure. True when this one crossed the threshold."""
        self.last = now
        if self.remaining(now) > 0:
            return False
        while self.times and now - self.times[0] > window:
            self.times.popleft()
        self.times.append(now)
        if len(self.times) < limit:
            return False
        self.times.clear()
        self.locked_until = now + lock
        return True


class LoginThrottle:
    """Thread-safe throttle keyed by peer IP, with an injected clock."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._ips: dict[str, _Bucket] = {}
        self._global = _Bucket()

    def __repr__(self) -> str:
        return "LoginThrottle()"

    def tracked_ips(self) -> int:
        with self._lock:
            return len(self._ips)

    def check(self, ip: str) -> int:
        """Seconds the caller must wait (0 means open)."""
        with self._lock:
            now = self._clock()
            left = self._global.remaining(now)
            bucket = self._ips.get(ip)
            if bucket is not None:
                left = max(left, bucket.remaining(now))
            return int(left + 0.999) if left > 0 else 0

    def record_failure(self, ip: str) -> str:
        """Returns 'none', 'ip_lock' or 'global_lock' when a threshold was just crossed."""
        with self._lock:
            now = self._clock()
            bucket = self._ips.pop(ip, None) or _Bucket()
            self._ips[ip] = bucket
            self._trim()
            ip_hit = bucket.fail(now, IP_FAILS, IP_WINDOW, IP_LOCK)
            global_hit = self._global.fail(now, GLOBAL_FAILS, GLOBAL_WINDOW, GLOBAL_LOCK)
            if global_hit:
                return "global_lock"
            return "ip_lock" if ip_hit else "none"

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._ips.pop(ip, None)

    def _trim(self) -> None:
        while len(self._ips) > MAX_IPS:
            del self._ips[next(iter(self._ips))]
