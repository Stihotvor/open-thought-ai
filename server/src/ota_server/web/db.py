"""Read-only database access for the web pages (decision rule 7, dba rules 4, 6, 7).

One short READ ONLY transaction per request, at most three at once. Logs hold the error class
name only, never the URL or the SQL.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from ota_server.db.engine import connect as _connect
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

MAX_CONNECTIONS = 3
ACQUIRE_TIMEOUT_S = 2.0
STATEMENT_TIMEOUT = "3s"
LOCK_TIMEOUT = "1s"
SEMAPHORE = threading.BoundedSemaphore(MAX_CONNECTIONS)
SETUP_SQL = (
    "SET TRANSACTION READ ONLY",
    f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'",
    f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'",
)

Connect = Callable[[DbSettings], Connection]


def unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="Database unavailable")


def _open(settings: DbSettings, connect: Connect) -> Connection:
    """Connect and run the transaction setup. Closes the connection if the setup fails."""
    connection = connect(settings)
    try:
        for statement in SETUP_SQL:
            connection.execute(text(statement))
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def db_conn(
    settings: DbSettings,
    *,
    connect: Connect = _connect,
    sem: threading.BoundedSemaphore = SEMAPHORE,
) -> Iterator[Connection]:
    """Yield a connection inside a READ ONLY transaction. Database errors give a 503."""
    if not sem.acquire(timeout=ACQUIRE_TIMEOUT_S):
        log.warning("web database slots are busy")
        raise unavailable()
    connection: Connection | None = None
    try:
        connection = _open(settings, connect)
        yield connection
    except OperationalError as exc:
        log.error("web database error (%s)", type(exc.orig).__name__)
        raise unavailable() from None
    finally:
        try:
            if connection is not None:
                connection.close()
        finally:
            sem.release()
