"""Restore check: restore a dump into a throw-away database and compare it with the source.

Guard (decision rule 10): needs OTA_SCRATCH_ADMIN_URL on a server that
holds the marker database `ota_scratch_allowed`. The target is a fresh `ota_scratch_<random>`
database created here, and only that database is dropped. Connection data reaches pg_restore
through libpq env vars. Every error has a fixed message and is raised `from None`.
"""

import logging
import subprocess  # nosec B404 - fixed argv, no shell
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager, suppress
from pathlib import Path
from typing import Any, Protocol

import httpx
import psycopg
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from ota_server.db.backup import Runner, _child_env, _libpq_env
from ota_server.db.backup_settings import BackupSettings
from ota_server.db.names import (
    SCRATCH_PREFIX,
    schema_name,
    scratch_collection_name,
    scratch_database_name,
)
from ota_server.db.qdrant import QdrantError, make_client, restore_snapshot

MARKER_DATABASE = "ota_scratch_allowed"
TABLES = ("conversation", "turn", "settings", "mcp_server", "tool")
ALL_COUNTED = (*TABLES, "alembic_version")
CONNECT_TIMEOUT_SECONDS = 5
SKIPPED_LINE = b"SET transaction_timeout = 0;"

MSG_NO_ADMIN = "refused: OTA_SCRATCH_ADMIN_URL is not set"
MSG_NO_SOURCE = "refused: OTA_DATABASE_URL is not set"
MSG_NO_MARKER = "refused: the scratch server has no ota_scratch_allowed marker database"
MSG_EXISTS = "refused: the scratch database name already exists"
MSG_NO_DUMP = "refused: the dump file does not exist"
MSG_QDRANT_URL = "refused: OTA_TEST_QDRANT_URL is not set or equals OTA_QDRANT_URL"
REFUSALS = frozenset({MSG_NO_ADMIN, MSG_NO_SOURCE, MSG_NO_MARKER, MSG_EXISTS, MSG_NO_DUMP})
MSG_FAILED = "the restore check failed"
MSG_RESTORE = "pg_restore failed"
MSG_SEQUENCE = "the restored turn sequence does not continue after the source maximum"
MSG_QDRANT = "the Qdrant restore check failed"

log = logging.getLogger(__name__)


class RestoreError(RuntimeError):
    """A restore check step failed or was refused. The message is fixed, never a secret."""


class Connection(Protocol):
    def execute(self, query: str, params: tuple[Any, ...] = ...) -> Any: ...


Connect = Callable[..., AbstractContextManager[Connection]]


@contextmanager
def _psycopg_connect(url: SecretStr, *, autocommit: bool = False) -> Any:
    parsed = make_url(url.get_secret_value()).set(drivername="postgresql")
    conninfo = parsed.render_as_string(hide_password=False)
    with psycopg.connect(
        conninfo, autocommit=autocommit, connect_timeout=CONNECT_TIMEOUT_SECONDS
    ) as connection:
        yield connection


def _with_database(url: SecretStr, database: str) -> SecretStr:
    parsed = make_url(url.get_secret_value()).set(database=database)
    return SecretStr(parsed.render_as_string(hide_password=False))


def _check_urls(settings: BackupSettings) -> tuple[SecretStr, SecretStr]:
    admin, source = settings.scratch_admin_url, settings.database_url
    if admin is None:
        raise RestoreError(MSG_NO_ADMIN)
    if source is None:
        raise RestoreError(MSG_NO_SOURCE)
    return admin, source


def _exists(connection: Connection, name: str) -> bool:
    row = connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    return row is not None


def _guard(connection: Connection, name: str) -> None:
    if not _exists(connection, MARKER_DATABASE):
        raise RestoreError(MSG_NO_MARKER)
    if _exists(connection, name):
        raise RestoreError(MSG_EXISTS)


def _drop(connect: Connect, admin: SecretStr, name: str) -> None:
    """Drop the database this run created. Never anything without the scratch prefix."""
    if not name.startswith(SCRATCH_PREFIX):
        return
    try:
        with connect(admin, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    except Exception:
        log.warning("could not drop the scratch database %s", name)


def filter_restore_script(script: bytes) -> bytes:
    """Drop the `SET transaction_timeout` line that servers older than 17 do not know."""
    lines = script.splitlines(keepends=True)
    return b"".join(line for line in lines if line.rstrip(b"\r\n") != SKIPPED_LINE)


def _pg_restore(runner: Runner, admin: SecretStr, name: str, dump: Path) -> None:
    env = _child_env(_libpq_env(_with_database(admin, name)))
    script_argv = ["pg_restore", "--no-owner", "--no-acl", "-f", "-", str(dump)]
    script = runner(script_argv, env=env, capture_output=True, check=False)
    if script.returncode != 0:
        log.error("pg_restore failed (exit code %d)", script.returncode)
        raise RestoreError(MSG_RESTORE)
    psql_argv = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-d", name]
    done = runner(
        psql_argv,
        env=env,
        input=filter_restore_script(script.stdout),
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        log.error("psql restore failed (exit code %d)", done.returncode)
        raise RestoreError(MSG_RESTORE)


def _rows(connection: Connection, query: str, params: tuple[Any, ...] = ()) -> list[Any]:
    return [tuple(row) for row in connection.execute(query, params).fetchall()]


def _scalar(connection: Connection, query: str, params: tuple[Any, ...] = ()) -> Any:
    return connection.execute(query, params).fetchone()[0]


def snapshot_state(connection: Connection, schema: str) -> dict[str, Any]:
    """Row counts, constraints, indexes, identity flag and turn sequence of one schema.

    The search_path is pinned to the schema first, so names render the same on every connection.
    """
    connection.execute("SELECT set_config('search_path', %s, false)", (f'"{schema}"',))
    counts = {
        table: int(_scalar(connection, f'SELECT count(*) FROM "{schema}"."{table}"'))
        for table in ALL_COUNTED
    }
    return {
        "counts": counts,
        "constraints": _rows(
            connection,
            "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)"
            " FROM pg_constraint WHERE connamespace = %s::regnamespace ORDER BY 1, 2",
            (schema,),
        ),
        "indexes": _rows(
            connection,
            "SELECT tablename, indexname, indexdef FROM pg_indexes"
            " WHERE schemaname = %s ORDER BY 1, 2",
            (schema,),
        ),
        "identity": _scalar(
            connection,
            "SELECT attidentity FROM pg_attribute WHERE attrelid = %s::regclass AND attname = 'id'",
            (f'"{schema}"."turn"',),
        ),
        "last_value": _scalar(
            connection,
            "SELECT last_value FROM pg_sequences WHERE schemaname = %s"
            " AND sequencename = 'turn_id_seq'",
            (schema,),
        ),
    }


def _diff(source: dict[str, Any], restored: dict[str, Any]) -> list[str]:
    lines = [
        f"{table}: source {count}, restored {restored['counts'][table]}"
        for table, count in source["counts"].items()
        if restored["counts"][table] != count
    ]
    lines += [
        f"{key} differs"
        for key in ("constraints", "indexes", "identity", "last_value")
        if source[key] != restored[key]
    ]
    return lines


def compare(source: dict[str, Any], restored: dict[str, Any]) -> None:
    """Raise RestoreError with a diff when the restored copy differs from the source."""
    lines = _diff(source, restored)
    if lines:
        raise RestoreError("the restored copy differs from the source: " + "; ".join(lines))


def _max_turn(connection: Connection, schema: str) -> int:
    return int(_scalar(connection, f'SELECT coalesce(max(id), 0) FROM "{schema}"."turn"'))


def _check_sequence(connection: Connection, schema: str, source_max: int) -> None:
    """Insert one turn into the restored copy. Its id must come after the source maximum."""
    conversation = _scalar(
        connection, f'INSERT INTO "{schema}"."conversation" DEFAULT VALUES RETURNING id'
    )
    new_id = _scalar(
        connection,
        f'INSERT INTO "{schema}"."turn" (conversation_id, role, content)'
        " VALUES (%s, 'user', 'restore-check') RETURNING id",
        (conversation,),
    )
    if int(new_id) <= source_max:
        raise RestoreError(MSG_SEQUENCE)


def _verify(connect: Connect, source: SecretStr, scratch: SecretStr, schema: str) -> dict[str, int]:
    with connect(source) as connection:
        before = snapshot_state(connection, schema)
        source_max = _max_turn(connection, schema)
    with connect(scratch) as connection:
        after = snapshot_state(connection, schema)
        compare(before, after)
        _check_sequence(connection, schema, source_max)
    return dict(after["counts"])


def _create_and_verify(
    connect: Connect, runner: Runner, settings: BackupSettings, dump: Path, name: str
) -> dict[str, int]:
    admin, source = _check_urls(settings)
    schema = schema_name(settings.device_id)
    with connect(admin, autocommit=True) as connection:
        _guard(connection, name)
        connection.execute(f'CREATE DATABASE "{name}"')
    try:
        _pg_restore(runner, admin, name, dump)
        return _verify(connect, source, _with_database(admin, name), schema)
    finally:
        _drop(connect, admin, name)


def run_restore_check(
    settings: BackupSettings,
    dump: Path,
    *,
    connect: Connect = _psycopg_connect,
    runner: Runner = subprocess.run,
) -> dict[str, int]:
    """Restore dump into a new scratch database, compare, drop it. Return the row counts."""
    if not Path(dump).is_file():
        raise RestoreError(MSG_NO_DUMP)
    name = scratch_database_name()
    if not name.startswith(SCRATCH_PREFIX):
        raise RestoreError(MSG_FAILED)
    try:
        return _create_and_verify(connect, runner, settings, Path(dump), name)
    except RestoreError:
        raise
    except Exception:
        raise RestoreError(MSG_FAILED) from None


def _qdrant_url(settings: BackupSettings) -> SecretStr:
    url, production = settings.test_qdrant_url, settings.qdrant_url
    if url is None:
        raise RestoreError(MSG_QDRANT_URL)
    same = production is not None and (
        url.get_secret_value().rstrip("/") == production.get_secret_value().rstrip("/")
    )
    if same:
        raise RestoreError(MSG_QDRANT_URL)
    return url


def _qdrant_count(client: httpx.Client, collection: str) -> int:
    response = client.post(f"/collections/{collection}/points/count", json={"exact": True})
    response.raise_for_status()
    return int(response.json()["result"]["count"])


def run_qdrant_check(
    settings: BackupSettings,
    archive: Path,
    expected_points: int,
    *,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Restore a collection archive into a scratch collection of OTA_TEST_QDRANT_URL only."""
    url = _qdrant_url(settings)
    collection = scratch_collection_name()
    client = make_client(url, settings.test_qdrant_api_key, transport)
    try:
        restore_snapshot(client, archive, collection)
        count = _qdrant_count(client, collection)
    except (QdrantError, httpx.HTTPError, KeyError, TypeError, ValueError):
        raise RestoreError(MSG_QDRANT) from None
    finally:
        with suppress(httpx.HTTPError):
            client.delete(f"/collections/{collection}")
        client.close()
    if count != expected_points:
        raise RestoreError(f"points: source {expected_points}, restored {count}")
    return count
