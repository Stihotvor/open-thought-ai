"""In-memory admin sessions with idle and absolute limits (admin login rules 2, 6)."""

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Session:
    """One login. The id and csrf values never appear in repr or str."""

    id: str
    csrf: str
    created: float
    last_seen: float
    reauth_at: float

    def __repr__(self) -> str:
        return f"Session(created={self.created}, last_seen={self.last_seen})"

    __str__ = __repr__


class SessionStore:
    """Thread-safe session table with an injected clock and a size cap."""

    def __init__(
        self,
        clock: Callable[[], float],
        idle: float = 1800,
        absolute: float = 28800,
        max_sessions: int = 64,
    ) -> None:
        self._clock = clock
        self._idle = idle
        self._absolute = absolute
        self._max = max_sessions
        self._lock = threading.Lock()
        self._items: dict[str, Session] = {}

    def __repr__(self) -> str:
        return f"SessionStore(count={len(self)})"

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def _new(self, now: float) -> Session:
        s = Session(secrets.token_urlsafe(32), secrets.token_urlsafe(32), now, now, now)
        self._items[s.id] = s
        while len(self._items) > self._max:
            oldest = min(self._items.values(), key=lambda x: x.created)
            del self._items[oldest.id]
        return s

    def _expired(self, s: Session, now: float) -> bool:
        return now - s.last_seen > self._idle or now - s.created > self._absolute

    def _live(self, sid: str, now: float) -> Session | None:
        s = self._items.get(sid)
        if s is None:
            return None
        if self._expired(s, now):
            del self._items[sid]
            return None
        return s

    def create(self) -> Session:
        with self._lock:
            return self._new(self._clock())

    def get(self, sid: str) -> Session | None:
        with self._lock:
            now = self._clock()
            s = self._live(sid, now)
            if s is not None:
                s.last_seen = now
            return s

    def rotate(self, old_id: str) -> Session | None:
        """Replace a live session with a new id and csrf. Keeps the original created time."""
        with self._lock:
            now = self._clock()
            old = self._live(old_id, now)
            if old is None:
                return None
            del self._items[old_id]
            new = self._new(now)
            new.created = old.created
            return new

    def delete(self, sid: str) -> None:
        with self._lock:
            self._items.pop(sid, None)

    def mark_reauth(self, sid: str) -> None:
        with self._lock:
            now = self._clock()
            s = self._live(sid, now)
            if s is not None:
                s.reauth_at = now

    def sweep(self) -> int:
        """Drop every expired session. Returns how many were removed."""
        with self._lock:
            now = self._clock()
            dead = [k for k, s in self._items.items() if self._expired(s, now)]
            for k in dead:
                del self._items[k]
            return len(dead)
