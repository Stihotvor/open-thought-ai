"""Login failure throttle: per-IP and global locks (admin login rules 2, 9)."""

import threading
from collections import deque
from collections.abc import Callable

IP_FAILS, IP_WINDOW, IP_LOCK = 5, 300.0, 900.0
GLOBAL_FAILS, GLOBAL_WINDOW, GLOBAL_LOCK = 20, 900.0, 900.0
MAX_IPS = 1024
FULL_WAIT = 60  # seconds a new IP waits when the table is full of active locks
BUSY_WAIT = 1  # seconds to wait when the in-flight and recent failures fill the budget


class _Bucket:
    """Failure times inside a window, plus the end of the current lock."""

    def __init__(self) -> None:
        self.times: deque[float] = deque()
        self.locked_until = 0.0
        self.last = 0.0
        self.inflight = 0

    def remaining(self, now: float) -> float:
        return max(0.0, self.locked_until - now)

    def used(self, now: float, window: float) -> int:
        """Recent failures plus attempts in flight."""
        while self.times and now - self.times[0] > window:
            self.times.popleft()
        return len(self.times) + self.inflight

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

    def __init__(self, clock: Callable[[], float], global_limit: int = GLOBAL_FAILS) -> None:
        self._clock = clock
        self._global_limit = global_limit
        self._lock = threading.Lock()
        self._ips: dict[str, _Bucket] = {}
        self._global = _Bucket()

    def __repr__(self) -> str:
        return "LoginThrottle()"

    def tracked_ips(self) -> int:
        with self._lock:
            return len(self._ips)

    def clear(self) -> None:
        """Reset the global bucket and every IP bucket (break-glass unlock)."""
        with self._lock:
            self._global = _Bucket()
            self._ips.clear()

    def is_locked(self, ip: str) -> bool:
        return self.check(ip) > 0

    def check(self, ip: str) -> int:
        """Seconds the caller must wait (0 means open)."""
        with self._lock:
            now = self._clock()
            left = self._global.remaining(now)
            bucket = self._ips.get(ip)
            if bucket is not None:
                left = max(left, bucket.remaining(now))
            return self._wait(left)

    def begin(self, ip: str) -> int:
        """Reserve one attempt. Returns 0 when reserved, else the seconds to wait."""
        with self._lock:
            now = self._clock()
            left = self._global.remaining(now)
            bucket = self._ips.pop(ip, None)
            if bucket is None:
                if not self._make_room(now):
                    return max(FULL_WAIT, self._wait(left))
                bucket = _Bucket()
            self._ips[ip] = bucket
            left = max(left, bucket.remaining(now))
            if left > 0:
                return self._wait(left)
            if bucket.used(now, IP_WINDOW) >= IP_FAILS:
                return BUSY_WAIT
            bucket.inflight += 1
            bucket.last = now
            return 0

    def release(self, ip: str) -> None:
        """Give back a reservation that ended without a failure or a success."""
        with self._lock:
            bucket = self._ips.get(ip)
            if bucket is not None and bucket.inflight > 0:
                bucket.inflight -= 1

    def record_failure(self, ip: str) -> str:
        """Returns 'none', 'ip_lock' or 'global_lock' when a threshold was just crossed."""
        with self._lock:
            now = self._clock()
            bucket = self._ips.pop(ip, None)
            if bucket is None and self._make_room(now):
                bucket = _Bucket()
            ip_hit = False
            if bucket is not None:
                self._ips[ip] = bucket
                bucket.inflight = max(0, bucket.inflight - 1)
                ip_hit = bucket.fail(now, IP_FAILS, IP_WINDOW, IP_LOCK)
            global_hit = self._global_limit > 0 and self._global.fail(
                now, self._global_limit, GLOBAL_WINDOW, GLOBAL_LOCK
            )
            if global_hit:
                return "global_lock"
            return "ip_lock" if ip_hit else "none"

    def record_success(self, ip: str) -> None:
        with self._lock:
            bucket = self._ips.get(ip)
            if bucket is None:
                return
            bucket.inflight = max(0, bucket.inflight - 1)
            bucket.times.clear()
            if bucket.inflight == 0 and bucket.remaining(self._clock()) == 0:
                del self._ips[ip]

    @staticmethod
    def _wait(left: float) -> int:
        return int(left + 0.999) if left > 0 else 0

    def _make_room(self, now: float) -> bool:
        """Evict the oldest idle bucket until a new one fits. Never evicts an active lock
        or an attempt in flight. False when the table is full of those (fail closed)."""
        while len(self._ips) >= MAX_IPS:
            victim = next(
                (k for k, b in self._ips.items() if b.inflight == 0 and b.remaining(now) == 0),
                None,
            )
            if victim is None:
                return False
            del self._ips[victim]
        return True
