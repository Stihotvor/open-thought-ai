"""pg_dump core for the nightly backup and the pre-migration dump.

Connection data goes to the child process through libpq env vars only. Errors carry fixed
messages and are raised `from None`. The log holds the exit code and the first line of stderr.
"""

import fcntl
import logging
import os
import re
import secrets
import subprocess  # nosec B404 - fixed argv, no shell
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from ota_server.db.names import DEVICE_ID_PATTERN, schema_name

NIGHTLY = "nightly"
PRE_MIGRATION = "pre-migration"
KINDS = (NIGHTLY, PRE_MIGRATION)
LOCK_NAME = ".backup.lock"
TEMP_PREFIX = ".tmp-"
CONNECT_TIMEOUT_SECONDS = 5
DUMP_TIMEOUT_SECONDS = 3600
PG_CONNECT_TIMEOUT = "10"
PROBE_OPTIONS = "-c statement_timeout=30s -c idle_in_transaction_session_timeout=30s"

MSG_URL_INVALID = "the database URL is not valid"
MSG_URL_OPTION = "the database URL has an unsupported query option (only sslmode is allowed)"
MSG_VERSION = "cannot read the pg_dump version"
MSG_OLD_CLIENT = "pg_dump is older than the database server"
MSG_PROBE = "cannot read the schema state from the database"
MSG_EMPTY = "the schema is missing or has no tables"
MSG_LOCKED = "another backup is running"
MSG_DUMP_FAILED = "pg_dump failed"
MSG_TIMEOUT = "pg_dump timed out"
MSG_LOCK_FILE = "cannot open the backup lock file"
MSG_WRITE = "cannot write the backup file"
MSG_ARGS = "kind must be nightly or pre-migration and keep must be at least 1"

log = logging.getLogger(__name__)

Runner = Callable[..., "subprocess.CompletedProcess[bytes]"]
Probe = Callable[[SecretStr, str], tuple[int, int]]
_VERSION_PATTERN = re.compile(rb"(\d+)(?:\.\d+)*")


class BackupError(RuntimeError):
    """A backup step failed. The message is fixed and never holds a secret."""


def _fail(message: str) -> BackupError:
    return BackupError(message)


def _libpq_env(url: SecretStr) -> dict[str, str]:
    """Split the URL into PG* vars. Only sslmode is accepted as a query option."""
    try:
        parsed = make_url(url.get_secret_value())
    except Exception:
        raise _fail(MSG_URL_INVALID) from None
    if set(parsed.query) - {"sslmode"}:
        raise _fail(MSG_URL_OPTION)
    values = {
        "PGHOST": parsed.host,
        "PGPORT": None if parsed.port is None else str(parsed.port),
        "PGUSER": parsed.username,
        "PGDATABASE": parsed.database,
        "PGPASSWORD": parsed.password,
        "PGSSLMODE": parsed.query.get("sslmode"),
    }
    env = {k: v for k, v in values.items() if isinstance(v, str) and v}
    return env


def _child_env(libpq: dict[str, str]) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k == "PATH"}
    return {**base, **libpq, "PGCONNECT_TIMEOUT": PG_CONNECT_TIMEOUT}


def _client_major(runner: Runner) -> int:
    try:
        done = runner(["pg_dump", "--version"], capture_output=True, check=False)
        match = _VERSION_PATTERN.search(done.stdout.split(b")", 1)[-1])
    except Exception:
        raise _fail(MSG_VERSION) from None
    if done.returncode != 0 or match is None:
        raise _fail(MSG_VERSION)
    return int(match.group(1))


def _probe(url: SecretStr, schema: str) -> tuple[int, int]:
    """Return (server_version_num, table count of the schema). Count 0 if it is missing."""
    engine = create_engine(
        url.get_secret_value(),
        poolclass=NullPool,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS, "options": PROBE_OPTIONS},
    )
    try:
        with engine.begin() as connection:
            version = int(connection.execute(text("SHOW server_version_num")).scalar_one())
            tables = connection.execute(
                text(
                    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = :schema AND c.relkind IN ('r', 'p')"
                ),
                {"schema": schema},
            ).scalar_one()
            return version, int(tables)
    finally:
        engine.dispose()


def _check_state(url: SecretStr, schema: str, runner: Runner, probe: Probe) -> None:
    client = _client_major(runner)
    try:
        server_version, tables = probe(url, schema)
    except Exception:
        raise _fail(MSG_PROBE) from None
    if client < server_version // 10000:
        raise _fail(MSG_OLD_CLIENT)
    if tables == 0:
        raise _fail(MSG_EMPTY)


def _open_lock(directory: Path) -> int:
    try:
        descriptor = os.open(directory / LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        raise _fail(MSG_LOCK_FILE) from None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        raise _fail(MSG_LOCKED) from None
    return descriptor


def _ensure_dir(directory: Path) -> None:
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
    except OSError:
        raise _fail(MSG_WRITE) from None


def _log_failure(done: "subprocess.CompletedProcess[bytes]") -> None:
    first = (done.stderr or b"").decode("utf-8", "replace").splitlines()[:1]
    log.error("pg_dump failed (exit code %d): %s", done.returncode, first[0] if first else "")


def _run_dump(runner: Runner, schema: str, env: dict[str, str], temp: Path, final: Path) -> None:
    argv = ["pg_dump", "-n", schema, "-Fc", "--no-owner", "--no-acl"]
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        done = runner(
            argv,
            env=env,
            stdout=handle,
            stderr=subprocess.PIPE,
            check=False,
            timeout=DUMP_TIMEOUT_SECONDS,
        )
        if done.returncode != 0:
            _log_failure(done)
            raise _fail(MSG_DUMP_FAILED) from None
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, final)
    _fsync_dir(final.parent)


def _fsync_dir(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _file_pattern(kind: str, device_id: str | None) -> re.Pattern[str]:
    ident = re.escape(schema_name(device_id)) if device_id else f"ota_{DEVICE_ID_PATTERN.pattern}"
    return re.compile(rf"{ident}\.{re.escape(kind)}\.(\d{{8}}T\d{{12}}Z)\.dump")


def prune(backup_dir: Path, kind: str, keep: int, device_id: str | None = None) -> None:
    """Delete all but the newest `keep` files that match this module's own name pattern."""
    if kind not in KINDS or keep < 1:
        raise _fail(MSG_ARGS)
    pattern = _file_pattern(kind, device_id)
    try:
        entries = [p for p in Path(backup_dir).iterdir() if pattern.fullmatch(p.name)]
    except FileNotFoundError:
        return
    ordered = sorted(entries, key=lambda p: (_stamp(pattern, p), p.name), reverse=True)
    for stale in ordered[keep:]:
        stale.unlink(missing_ok=True)


def _stamp(pattern: re.Pattern[str], path: Path) -> str:
    match = pattern.fullmatch(path.name)
    return match.group(1) if match else ""


def _new_names(directory: Path, schema: str, kind: str) -> tuple[Path, Path]:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    final = directory / f"{schema}.{kind}.{stamp}.dump"
    return directory / f"{TEMP_PREFIX}{secrets.token_hex(8)}.part", final


def dump_schema(
    url: SecretStr,
    device_id: str,
    backup_dir: Path,
    kind: str,
    keep: int,
    runner: Runner = subprocess.run,
    probe: Probe = _probe,
) -> Path:
    """Dump ota_<device_id> to backup_dir atomically, prune old files, return the new path.

    Raises BackupError (fixed message) and ValueError for an invalid device id.
    """
    schema = schema_name(device_id)
    if kind not in KINDS or keep < 1:
        raise _fail(MSG_ARGS)
    env = _child_env(_libpq_env(url))
    directory = Path(backup_dir)
    _ensure_dir(directory)
    lock = _open_lock(directory)
    temp, final = _new_names(directory, schema, kind)
    try:
        _check_state(url, schema, runner, probe)
        _run_dump(runner, schema, env, temp, final)
        prune(directory, kind, keep, device_id)
    except OSError:
        raise _fail(MSG_WRITE) from None
    except subprocess.TimeoutExpired:
        raise _fail(MSG_TIMEOUT) from None
    except BackupError:
        raise
    except Exception:
        raise _fail(MSG_DUMP_FAILED) from None
    finally:
        temp.unlink(missing_ok=True)
        os.close(lock)
    return final
