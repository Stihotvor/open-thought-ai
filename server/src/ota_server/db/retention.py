"""run_retention(settings): delete conversations older than settings.retention_days.

One delete path for the CLI and the server loop. One direct connection per run. The batch loop
is in batch_loop.py. Never logs the URL or any conversation text.
"""

import contextlib
import logging
from typing import Any

from sqlalchemy import Connection, text

from ota_server.db.batch_loop import (
    MAX_BATCH,
    Connect,
    RetentionResult,
    clamp_batch,
    delete_batches,
    fail,
)
from ota_server.db.engine import connect as _connect
from ota_server.db.names import schema_name
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

__all__ = ["RetentionResult", "memory_days", "run_retention"]

DEFAULT_MEMORY_DAYS = 365  # equal to the column default of migration 0001

AGE = "coalesce(ended_at, started_at)"  # exactly the index expression
OLD = f"{AGE} < :cutoff"  # strict: a row at the cutoff stays
# the SQL below spells the expression out, so bandit B608 stays quiet

SETTINGS_SQL = "SELECT retention_days FROM settings"
CUTOFF_SQL = "SELECT now() - make_interval(days => CAST(:d AS integer))"
LOCK_SUFFIX = ":retention"  # a different key from migrate, so the two never block each other
COUNT_SQL = "SELECT count(*) FROM conversation WHERE coalesce(ended_at, started_at) < :cutoff"
DELETE_SQL = (
    "DELETE FROM conversation WHERE id IN ("
    "SELECT id FROM conversation WHERE coalesce(ended_at, started_at) < :cutoff "
    "ORDER BY coalesce(ended_at, started_at) LIMIT :batch FOR UPDATE SKIP LOCKED)"
)


def memory_days(settings: DbSettings) -> int:
    """memory_retention_days now: the default without a database. Blocking."""
    if settings.database_url is None:
        return DEFAULT_MEMORY_DAYS
    with contextlib.closing(_connect(settings)) as connection:
        sql = "SELECT memory_retention_days FROM settings"
        return int(connection.execute(text(sql)).scalar_one())


def _rowcount(result: Any) -> int:
    return int(result.rowcount)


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
        return fail(connection, exc, 0)
    return delete_batches(
        connection,
        schema_name(settings.device_id),
        sql=DELETE_SQL,
        params={"cutoff": cutoff},
        read_count=_rowcount,
        suffix=LOCK_SUFFIX,
        label="retention",
        batch=batch,
    )


def run_retention(
    settings: DbSettings,
    *,
    dry_run: bool = False,
    batch: int = MAX_BATCH,
    connect: Connect = _connect,
) -> RetentionResult:
    """Delete old conversations in batches. Returns the status and the deleted (or counted) rows."""
    batch = clamp_batch(batch)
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
