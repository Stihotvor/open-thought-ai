"""run_audit_retention(settings): purge old admin_audit rows through purge_admin_audit().

The app role cannot DELETE from admin_audit. A SECURITY DEFINER function does it, one batch per
call. Own advisory lock, at most MAX_BATCHES batches per run. Logs counts only.
"""

import logging

from sqlalchemy import Connection, text

from ota_server.db.engine import connect as _connect
from ota_server.db.names import schema_name
from ota_server.db.retention import (
    DEFAULT_BATCH,
    Connect,
    RetentionResult,
    _delete_batches,
    _fail,
)
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

AUDIT_LOCK_SUFFIX = ":audit-retention"
MAX_BATCHES = 200
SETTINGS_SQL = "SELECT audit_retention_days FROM settings"
PREVIOUS_SQL = (
    "SELECT (detail->>'effective_days')::integer FROM admin_audit "
    "WHERE event = 'audit_purge' ORDER BY id DESC LIMIT 1"
)
PURGE_SQL = "SELECT purge_admin_audit(:batch, false)"
DRY_SQL = "SELECT purge_admin_audit(:batch, true)"
LABEL = "retention phase=audit"


def _count(result: object) -> int:
    return int(result.scalar() or 0)  # type: ignore[attr-defined]


def _warn_on_change(connection: Connection, days: int) -> None:
    """Warn when the effective days differ from the days of the last purge (a lowered setting)."""
    previous = connection.execute(text(PREVIOUS_SQL)).scalar()
    effective = max(days, 30)
    if previous is not None and int(previous) != effective:
        log.warning(
            "%s retention days changed since the last purge: %d -> %d",
            LABEL,
            int(previous),
            effective,
        )


def _run(
    connection: Connection, settings: DbSettings, dry_run: bool, batch: int
) -> RetentionResult:
    try:
        days = connection.execute(text(SETTINGS_SQL)).scalar()
        if days is None:
            log.warning("%s skipped: no settings row", LABEL)
            return RetentionResult("skipped", 0)
        if dry_run:
            count = connection.execute(text(DRY_SQL), {"batch": batch}).scalar()
            return RetentionResult("ok", int(count or 0))
        _warn_on_change(connection, int(days))
        connection.rollback()  # end the read transaction: the lock opens each batch
    except Exception as exc:
        return _fail(connection, exc, 0, LABEL)
    return _delete_batches(
        connection,
        schema_name(settings.device_id),
        sql=PURGE_SQL,
        params={},
        read_count=_count,
        suffix=AUDIT_LOCK_SUFFIX,
        label=LABEL,
        batch=batch,
        max_batches=MAX_BATCHES,
    )


def run_audit_retention(
    settings: DbSettings,
    *,
    dry_run: bool = False,
    batch: int = DEFAULT_BATCH,
    connect: Connect = _connect,
) -> RetentionResult:
    """Purge old admin_audit rows in batches. Returns the status and rows deleted or counted."""
    batch = max(1, min(500, batch))
    try:
        connection = connect(settings)
    except Exception as exc:
        log.error("%s cannot connect (%s)", LABEL, type(exc).__name__)
        return RetentionResult("failed", 0)
    try:
        result = _run(connection, settings, dry_run, batch)
    finally:
        connection.close()
    log.info("retention finished: phase=audit status=%s deleted=%d", result.status, result.deleted)
    return result
