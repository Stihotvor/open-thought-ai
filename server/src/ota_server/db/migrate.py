"""migrate(settings): take the advisory lock, create the schema, run Alembic, release the lock.

Never logs the database URL.
"""

import logging
from collections.abc import Callable

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text

from ota_server.db.engine import base_config
from ota_server.db.engine import connect as _connect
from ota_server.db.lock import (
    LOCK_APP_KEY as LOCK_APP_KEY,
)
from ota_server.db.lock import (
    LOCK_POLL_SECONDS,
    LOCK_WAIT_SECONDS,
    LockTimeoutError,
    acquire_lock,
    release_lock,
)
from ota_server.db.names import quoted_schema_name, schema_name
from ota_server.db.settings import DbSettings

DDL_LOCK_TIMEOUT = "30s"
RUN_STATEMENT_TIMEOUT = "30min"
RUN_IDLE_IN_TRANSACTION_TIMEOUT = "10min"

log = logging.getLogger(__name__)

Connect = Callable[[DbSettings], Connection]
Runner = Callable[[Config, str], None]


class MigrationError(RuntimeError):
    """A migration could not run. The message never holds the database URL."""


def _upgrade(config: Config, revision: str) -> None:
    command.upgrade(config, revision)


def _downgrade(config: Config, revision: str) -> None:
    command.downgrade(config, revision)


def _config(connection: Connection, schema: str) -> Config:
    config = base_config()
    config.set_main_option("version_table_schema", schema)
    config.attributes["connection"] = connection
    return config


def _ensure_schema(connection: Connection, device_id: str, schema: str) -> None:
    found = connection.execute(text("SELECT to_regnamespace(:schema)"), {"schema": schema})
    if found.scalar() is None:
        identifier = quoted_schema_name(device_id).as_string()
        connection.execute(text(f"CREATE SCHEMA {identifier}"))
    connection.commit()


def _run_locked(
    connection: Connection,
    settings: DbSettings,
    run: Callable[[Config], None],
    waits: tuple[float, float],
) -> None:
    schema = schema_name(settings.device_id)
    try:
        acquire_lock(connection, schema, *waits)
    except LockTimeoutError:
        raise MigrationError("timed out waiting for the migration lock") from None
    try:
        connection.commit()
        # Finite backstops for the run itself; the try-lock polling needs no override.
        connection.execute(text(f"SET statement_timeout = '{RUN_STATEMENT_TIMEOUT}'"))
        connection.execute(
            text(f"SET idle_in_transaction_session_timeout = '{RUN_IDLE_IN_TRANSACTION_TIMEOUT}'")
        )
        _ensure_schema(connection, settings.device_id, schema)
        connection.execute(text(f"SET lock_timeout = '{DDL_LOCK_TIMEOUT}'"))
        # Migrations hold no schema name: unqualified DDL lands in the device schema.
        identifier = quoted_schema_name(settings.device_id).as_string()
        connection.execute(text(f"SET search_path TO {identifier}"))
        connection.commit()
        run(_config(connection, schema))
    finally:
        release_lock(connection, schema)


def migrate(
    settings: DbSettings,
    *,
    downgrade: bool = False,
    allow_downgrade: bool = False,
    downgrade_target: str = "-1",
    lock_wait_seconds: float = LOCK_WAIT_SECONDS,
    poll_seconds: float = LOCK_POLL_SECONDS,
    connect: Connect = _connect,
    upgrade_fn: Runner = _upgrade,
    downgrade_fn: Runner = _downgrade,
) -> None:
    """Bring the device schema to head (or down to downgrade_target with allow_downgrade)."""
    if downgrade and not allow_downgrade:
        raise MigrationError("downgrade needs allow_downgrade=True")
    try:
        connection = connect(settings)
    except Exception as exc:
        log.error("cannot connect to the database (%s)", type(exc).__name__)
        raise MigrationError("cannot connect to the database") from None
    revision = downgrade_target if downgrade else "head"
    runner = downgrade_fn if downgrade else upgrade_fn
    try:
        _run_locked(
            connection,
            settings,
            lambda config: runner(config, revision),
            (lock_wait_seconds, poll_seconds),
        )
    finally:
        connection.close()
