"""Limit of the audit rows for failed logins: the first ones in full, the rest as one summary.

Per event and window, the first ROWS_PER_WINDOW occurrences get their own row. Later ones are
counted, and one summary row (reason `rate_limited`) holds the count when the window ends or the
server stops. Each event has its own budget, so a flood of one cannot hide another.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime

log = logging.getLogger(__name__)

ROWS_PER_WINDOW = 20
WINDOW_S = 900.0
FLUSH_INTERVAL_S = 30.0
MAX_IPS = 1024  # addresses remembered per window; `ips` in a summary never goes above it


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class _Window:
    started: float
    rows: int = 0
    count: int = 0
    ips: set[str] = field(default_factory=set)
    since: str = ""
    until: str = ""


@dataclass(frozen=True)
class Summary:
    event: str
    ip: str | None  # only when all counted attempts came from one address
    detail: dict[str, str | int]


class FailureAuditLimiter:
    """Used on the event loop only, like AuthState.verify_waiting."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._windows: dict[str, _Window] = {}
        self._ended: list[Summary] = []

    def admit(self, event: str, ip: str) -> bool:
        """True: write a row for this occurrence. False: it is counted for the summary."""
        now = self._clock()
        self._close_windows(now)
        window = self._windows.setdefault(event, _Window(now))
        if window.rows < ROWS_PER_WINDOW:
            window.rows += 1
            return True
        window.count += 1
        if len(window.ips) < MAX_IPS:
            window.ips.add(ip)
        window.until = _utc_now()
        window.since = window.since or window.until
        return False

    def take(self, everything: bool = False) -> list[Summary]:
        """The summaries of ended windows, or of all windows. Each is returned once."""
        self._close_windows(self._clock(), everything)
        ended, self._ended = self._ended, []
        return ended

    def _close_windows(self, now: float, everything: bool = False) -> None:
        for event, window in list(self._windows.items()):
            if everything or now - window.started >= WINDOW_S:
                del self._windows[event]
                if window.count:
                    self._ended.append(_summary(event, window))


def _summary(event: str, window: _Window) -> Summary:
    detail: dict[str, str | int] = {
        "reason": "rate_limited",
        "count": window.count,
        "ips": len(window.ips),
        "since": window.since,
        "until": window.until,
    }
    return Summary(event, next(iter(window.ips)) if len(window.ips) == 1 else None, detail)


async def summary_loop(
    write: Callable[[bool], Awaitable[None]],
    stop: asyncio.Event,
    interval: float = FLUSH_INTERVAL_S,
) -> None:
    """Call write(False) every interval, and write(True) once after stop is set."""
    last = False
    while not last:
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), interval)
        last = stop.is_set()  # read once: a stop during the write below gets its own last run
        try:
            await write(last)
        except Exception as exc:
            log.error("audit summary run crashed (%s)", type(exc).__name__)
