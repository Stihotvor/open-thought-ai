"""The per-schema session advisory lock shared by migrate and instance setup."""

import logging
import time

from sqlalchemy import Connection, text

LOCK_APP_KEY = 0x4F544149  # ASCII "OTAI"
LOCK_WAIT_SECONDS = 300.0
LOCK_POLL_SECONDS = 1.0

log = logging.getLogger(__name__)


class LockTimeoutError(RuntimeError):
    """The lock was not free within the wait bound."""


def acquire_lock(connection: Connection, schema: str, wait: float, poll: float) -> None:
    query = text("SELECT pg_try_advisory_lock(:app, hashtext(:schema))")
    deadline = time.monotonic() + wait
    while True:
        got = connection.execute(query, {"app": LOCK_APP_KEY, "schema": schema}).scalar()
        if got:
            return
        # End the poll transaction while waiting: an idle open one would block
        # CREATE INDEX CONCURRENTLY in the runner that holds the lock.
        connection.commit()
        if time.monotonic() >= deadline:
            log.error("advisory lock wait exceeded %.0f s for schema %s", wait, schema)
            raise LockTimeoutError("timed out waiting for the migration lock")
        time.sleep(poll)


def release_lock(connection: Connection, schema: str) -> None:
    """Roll back and unlock. A failure here is logged (class name only), never raised."""
    try:
        connection.rollback()
        connection.execute(
            text("SELECT pg_advisory_unlock(:app, hashtext(:schema))"),
            {"app": LOCK_APP_KEY, "schema": schema},
        )
    except Exception as exc:
        log.error("cannot release the advisory lock (%s)", type(exc).__name__)
