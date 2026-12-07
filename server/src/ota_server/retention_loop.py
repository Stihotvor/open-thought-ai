"""retention_loop(settings): run the retention job after a short delay, then every 24 hours.

A stopped server deletes nothing; the next start catches up. Logs the class name of an error
only, never its message.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.retention import run_retention
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

FIRST_DELAY = 60.0
INTERVAL = 86400.0

Sleep = Callable[[float], Awaitable[object]]


async def retention_loop(
    settings: DbSettings,
    *,
    first_delay: float = FIRST_DELAY,
    interval: float = INTERVAL,
    sleep: Sleep = asyncio.sleep,
) -> None:
    """Run forever. Every Exception is logged by class name; cancellation passes through."""
    await sleep(first_delay)
    while True:
        try:
            result = await asyncio.to_thread(run_retention, settings)
            log.info("retention run: status=%s deleted=%d", result.status, result.deleted)
        except Exception as exc:
            log.error("retention run crashed (%s)", type(exc).__name__)
        try:
            audit = await asyncio.to_thread(run_audit_retention, settings)
            log.info("audit retention run: status=%s deleted=%d", audit.status, audit.deleted)
        except Exception as exc:
            log.error("audit retention run crashed (%s)", type(exc).__name__)
        await sleep(interval)
