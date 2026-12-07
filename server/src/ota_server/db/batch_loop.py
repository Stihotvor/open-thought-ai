"""The batch loop shared by the retention phases (conversations and admin_audit).

Each batch is one transaction that starts with a transaction-level advisory lock (safe behind a
pooler). A statement timeout halves the batch. Logs the error class name only.
"""

import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

MAX_BATCH = 500
BATCH_FLOOR = 10
LOCK_SQL = "SELECT pg_try_advisory_xact_lock(:app, hashtext(CAST(:name AS text)))"

Connect = Callable[[DbSettings], Connection]
Hint = Callable[[Exception], str]  # extra text for the failure log line, "" for none


@dataclass(frozen=True)
class RetentionResult:
    status: str  # "ok", "skipped", "busy" or "failed"
    deleted: int


def clamp_batch(batch: int) -> int:
    """Keep a requested batch size between 1 and MAX_BATCH."""
    return max(1, min(MAX_BATCH, batch))


def no_hint(_exc: Exception) -> str:
    return ""


def _is_timeout(exc: OperationalError) -> bool:
    return type(exc.orig).__name__ == "QueryCanceled"


def fail(
    connection: Connection,
    exc: Exception,
    deleted: int,
    label: str = "retention",
    hint: Hint = no_hint,
) -> RetentionResult:
    """Log the class name (and the hint, if any), roll back, and return a failed result."""
    log.error("%s failed (%s)%s", label, type(exc).__name__, hint(exc))
    with contextlib.suppress(Exception):  # the original error is already logged
        connection.rollback()
    return RetentionResult("failed", deleted)


def _one_batch(
    connection: Connection,
    sql: str,
    params: dict[str, Any],
    batch: int,
    read_count: Callable[[Any], int],
) -> tuple[int, int]:
    """Run one batch. Returns (rows, batch size to use next). Raises on failure."""
    try:
        result = connection.execute(text(sql), {**params, "batch": batch})
    except OperationalError as exc:
        connection.rollback()
        if not _is_timeout(exc) or batch <= BATCH_FLOOR:
            raise
        return -1, max(BATCH_FLOOR, batch // 2)
    rows = read_count(result)
    connection.commit()
    return rows, batch


def delete_batches(
    connection: Connection,
    schema: str,
    *,
    sql: str,
    params: dict[str, Any],
    read_count: Callable[[Any], int],
    suffix: str,
    label: str,
    batch: int = MAX_BATCH,
    max_batches: int | None = None,
    hint: Hint = no_hint,
) -> RetentionResult:
    """Lock, delete one batch, commit, repeat until a short batch. Halves the batch on a timeout."""
    deleted = 0
    count = 0
    try:
        while True:
            locked = connection.execute(
                text(LOCK_SQL), {"app": LOCK_APP_KEY, "name": schema + suffix}
            )
            if not locked.scalar():
                log.info("%s lock is busy", label)
                return RetentionResult("busy", deleted)
            rows, next_batch = _one_batch(connection, sql, params, batch, read_count)
            if rows >= 0:
                deleted += rows
                count += 1
                if rows < batch:
                    return RetentionResult("ok", deleted)
                if max_batches is not None and count >= max_batches:
                    log.info("%s capped: batches=%d deleted=%d", label, count, deleted)
                    return RetentionResult("ok", deleted)
            batch = next_batch
    except Exception as exc:
        return fail(connection, exc, deleted, label, hint)
