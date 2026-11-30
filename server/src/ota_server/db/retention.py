"""run_retention(settings): delete conversations older than settings.retention_days.

One delete path for the CLI and the server loop. One direct connection per run. Each batch is
one transaction that starts with a transaction-level advisory lock (safe behind a pooler).
Never logs the URL or any conversation text.
"""

import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from ota_server.db.engine import connect as _connect
from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.names import schema_name
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

DEFAULT_BATCH = 500
BATCH_FLOOR = 10
AGE = "coalesce(ended_at, started_at)"  # exactly the index expression
OLD = f"{AGE} < :cutoff"  # strict: a row at the cutoff stays

SETTINGS_SQL = "SELECT retention_days FROM settings"
CUTOFF_SQL = "SELECT now() - make_interval(days => CAST(:d AS integer))"
LOCK_SUFFIX = ":retention"  # a different key from migrate, so the two never block each other
LOCK_SQL = "SELECT pg_try_advisory_xact_lock(:app, hashtext(CAST(:name AS text)))"
COUNT_SQL = f"SELECT count(*) FROM conversation WHERE {OLD}"
DELETE_SQL = (
    "DELETE FROM conversation WHERE id IN ("  # nosec B608 - constants only
    f"SELECT id FROM conversation WHERE {OLD} ORDER BY {AGE} LIMIT :batch "
    "FOR UPDATE SKIP LOCKED)"
)

Connect = Callable[[DbSettings], Connection]


@dataclass(frozen=True)
class RetentionResult:
    status: str  # "ok", "skipped", "busy" or "failed"
    deleted: int


def _is_timeout(exc: OperationalError) -> bool:
    return type(exc.orig).__name__ == "QueryCanceled"


def _fail(connection: Connection, exc: Exception, deleted: int) -> RetentionResult:
    log.error("retention failed (%s)", type(exc).__name__)
    with contextlib.suppress(Exception):  # the original error is already logged
        connection.rollback()
    return RetentionResult("failed", deleted)


def _one_batch(connection: Connection, cutoff: object, batch: int) -> tuple[int, int]:
    """Delete one batch. Returns (rows deleted, batch size to use next). Raises on failure."""
    try:
        result = connection.execute(text(DELETE_SQL), {"cutoff": cutoff, "batch": batch})
    except OperationalError as exc:
        connection.rollback()
        if not _is_timeout(exc) or batch <= BATCH_FLOOR:
            raise
        return -1, max(BATCH_FLOOR, batch // 2)
    connection.commit()
    return result.rowcount, batch


def _delete_batches(
    connection: Connection, schema: str, cutoff: object, batch: int
) -> RetentionResult:
    deleted = 0
    try:
        while True:
            locked = connection.execute(
                text(LOCK_SQL), {"app": LOCK_APP_KEY, "name": schema + LOCK_SUFFIX}
            )
            if not locked.scalar():
                log.info("retention lock is busy")
                return RetentionResult("busy", deleted)
            rows, next_batch = _one_batch(connection, cutoff, batch)
            if rows >= 0:
                deleted += rows
                if rows < batch:
                    return RetentionResult("ok", deleted)
            batch = next_batch
    except Exception as exc:
        return _fail(connection, exc, deleted)


def _run(
    connection: Connection, settings: DbSettings, dry_run: bool, batch: int
) -> RetentionResult:
    try:
        days = connection.execute(text(SETTINGS_SQL)).scalar()
        if days is None:
            log.warning("retention skipped: no settings row")
            return RetentionResult("skipped", 0)
        cutoff = connection.execute(text(CUTOFF_SQL), {"d": days}).scalar()
        if dry_run:
            count = connection.execute(text(COUNT_SQL), {"cutoff": cutoff}).scalar()
            return RetentionResult("ok", int(count or 0))
        connection.rollback()  # end the read transaction: the lock opens each batch
    except Exception as exc:
        return _fail(connection, exc, 0)
    return _delete_batches(connection, schema_name(settings.device_id), cutoff, batch)


def run_retention(
    settings: DbSettings,
    *,
    dry_run: bool = False,
    batch: int = DEFAULT_BATCH,
    connect: Connect = _connect,
) -> RetentionResult:
    """Delete old conversations in batches. Returns the status and the deleted (or counted) rows."""
    try:
        connection = connect(settings)
    except Exception as exc:
        log.error("retention cannot connect (%s)", type(exc).__name__)
        return RetentionResult("failed", 0)
    try:
        result = _run(connection, settings, dry_run, batch)
    finally:
        connection.close()
    log.info("retention finished: status=%s deleted=%d", result.status, result.deleted)
    return result
