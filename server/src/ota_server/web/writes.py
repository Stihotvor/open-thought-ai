"""Write routes: one short app-role transaction with the audit row last (decision D4).

The read opener `db_conn` is READ ONLY, so a write opens its own connection. Any failure
rolls back and answers 503 with a fixed text. Logs hold the error class name only.
"""

import logging
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from fastapi import Depends, HTTPException, Request
from sqlalchemy import Connection, text

from ..db.settings import DbSettings
from .auth_deps import client_ip, require_csrf, require_recent_auth, require_session
from .db import connect as connect_database
from .db import db_settings
from .db import unavailable as db_unavailable

log = logging.getLogger(__name__)

UNAVAILABLE_TEXT = "Service unavailable"
MAX_WRITES = 2
WRITE_SLOTS = threading.BoundedSemaphore(MAX_WRITES)
SETUP_SQL = (
    "SET LOCAL statement_timeout = '3s'",
    "SET LOCAL lock_timeout = '1s'",
)
# Route names (function names) of the dangerous writes; the route-list test reads this.
DANGEROUS_ROUTE_NAMES = frozenset(
    {
        "regenerate_token",
        "delete_tool",
        "forget_everything",
        "add_mcp_server",
        "change_mcp_server",
        "switch_mcp_server",
        "delete_mcp_server",
        "check_mcp_tools",
        "save_mcp_tools",
    }
)

write_deps = [Depends(require_session), Depends(require_csrf)]
dangerous_deps = [*write_deps, Depends(require_recent_auth)]


def unavailable() -> HTTPException:
    return db_unavailable(UNAVAILABLE_TEXT)


def open_write(settings: DbSettings) -> Connection:
    """A read-write connection of the app role with the timeouts set."""
    connection = connect_database(settings)
    try:
        for statement in SETUP_SQL:
            connection.execute(text(statement))
    except BaseException:
        connection.close()
        raise
    return connection


def _rollback(connection: Connection) -> None:
    try:
        connection.rollback()
    except Exception as exc:
        log.error("write rollback failed (%s)", type(exc).__name__)


@contextmanager
def write_transaction(
    request: Request, event: str, detail: Mapping[str, str | int] | None = None
) -> Iterator[Connection]:
    """Yield a write connection; on exit audit (strict) and commit, else roll back and 503."""
    settings = db_settings()
    if settings.database_url is None:
        raise unavailable()
    if not WRITE_SLOTS.acquire(blocking=False):
        log.warning("web write slots are busy")
        raise unavailable()
    connection: Connection | None = None
    try:
        connection = open_write(settings)
        yield connection
        request.app.state.auth.audit.record_strict(connection, event, client_ip(request), detail)
        connection.commit()
    except HTTPException:
        if connection is not None:
            _rollback(connection)
        raise
    except Exception as exc:
        log.error("web write failed (%s)", type(exc).__name__)
        if connection is not None:
            _rollback(connection)
        raise unavailable() from None
    finally:
        try:
            if connection is not None:
                connection.close()
        finally:
            WRITE_SLOTS.release()
