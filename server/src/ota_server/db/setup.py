"""setup_instance(settings): create the owner and app roles, the schema and the grants.

One transaction, behind the same session lock as migrate. Never logs or raises the
admin URL or a password; database errors become a fixed message.
"""

import logging
from collections.abc import Callable
from typing import Any

import psycopg.errors
from psycopg import sql
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.pool import NullPool

from ota_server.db.engine import CONNECT_TIMEOUT_SECONDS
from ota_server.db.lock import (
    LOCK_POLL_SECONDS,
    LOCK_WAIT_SECONDS,
    LockTimeoutError,
    acquire_lock,
    release_lock,
)
from ota_server.db.names import app_role, app_role_name, owner_role, quoted_schema_name, schema_name
from ota_server.db.setup_settings import SetupSettings

ROLE_FLAGS = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT"
# rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin, rolinherit
EXPECTED_FLAGS = (False, False, False, False, False, True, False)
APP_TIMEOUTS = (("statement_timeout", "10s"), ("idle_in_transaction_session_timeout", "30s"))
PG16 = 160000
WORK_LOCK_TIMEOUT = "30s"
WORK_STATEMENT_TIMEOUT = "5min"

log = logging.getLogger(__name__)


class SetupError(RuntimeError):
    """Setup failed. The message is fixed and never holds a URL, a password or a driver text."""


Connect = Callable[[SetupSettings], Connection]
Encrypt = Callable[[Connection, str, str], str]


def _connect(settings: SetupSettings) -> Connection:  # pragma: no cover - needs Postgres
    # Type narrowing only: setup_instance() raises SetupError on a missing URL before it calls here.
    assert settings.admin_database_url is not None  # nosec B101
    engine = create_engine(
        settings.admin_database_url.get_secret_value(),
        poolclass=NullPool,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )
    return engine.connect()


def _scram(connection: Connection, password: str, role: str) -> str:  # pragma: no cover
    """SCRAM-SHA-256 verifier made client side by libpq: the cleartext never leaves."""
    pgconn = connection.connection.driver_connection.pgconn  # type: ignore[union-attr]
    verifier: bytes = pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256")
    return verifier.decode()


def _plain(identifier: sql.Identifier) -> str:
    """The unquoted name. Names come from names.py and hold only [a-z0-9_]."""
    return identifier.as_string()[1:-1]


def _ddl(connection: Connection, statement: sql.Composable) -> None:
    connection.exec_driver_sql(statement.as_string())


def _scalar(connection: Connection, query: str, **params: Any) -> Any:
    return connection.execute(text(query), params).scalar()


def _step(steps: list[str], name: str) -> None:
    steps.append(name)
    log.info("setup step: %s", name)


def _check_createrole(connection: Connection) -> bool:
    """Return True for a superuser. Raise unless the admin may create roles."""
    row = connection.execute(
        text(
            "SELECT rolsuper OR rolcreaterole, rolsuper FROM pg_roles WHERE rolname = current_user"
        )
    ).first()
    if row is None or not row[0]:
        raise SetupError("the admin role needs CREATEROLE or superuser rights")
    return bool(row[1])


def _role_exists(connection: Connection, name: str) -> bool:
    row = connection.execute(
        text(
            "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls,"
            " rolcanlogin, rolinherit FROM pg_roles WHERE rolname = :name"
        ),
        {"name": name},
    ).first()
    if row is None:
        return False
    member = connection.execute(
        text(
            "SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member"
            " WHERE r.rolname = :name LIMIT 1"
        ),
        {"name": name},
    ).first()
    if tuple(row) != EXPECTED_FLAGS or member is not None:
        raise SetupError("an existing role has unexpected flags; nothing was changed")
    return True


def _password(settings: SetupSettings, owner: bool) -> str:
    secret = settings.owner_db_password if owner else settings.app_db_password
    return secret.get_secret_value()


def _verifier(connection: Connection, encrypt: Encrypt, password: str, role: sql.Identifier) -> str:
    return encrypt(connection, password, _plain(role))


def _create_role(connection: Connection, role: sql.Identifier, verifier: str) -> None:
    statement = sql.SQL("CREATE ROLE {} {} PASSWORD {}").format(
        role, sql.SQL(ROLE_FLAGS), sql.Literal(verifier)
    )
    try:
        _ddl(connection, statement)
    except Exception as exc:
        if isinstance(getattr(exc, "orig", None), psycopg.errors.DuplicateObject):
            raise SetupError("a role appeared during setup; run it again") from None
        raise


def _ensure_role(
    connection: Connection,
    steps: list[str],
    encrypt: Encrypt,
    role: sql.Identifier,
    kind: str,
    password: str,
    rotate: bool,
) -> None:
    """Create the role behind a pg_roles check, or rotate its password when asked."""
    if not _role_exists(connection, _plain(role)):
        _create_role(connection, role, _verifier(connection, encrypt, password, role))
        _step(steps, f"create_{kind}_role")
    elif rotate:
        verifier = _verifier(connection, encrypt, password, role)
        _ddl(connection, sql.SQL("ALTER ROLE {} PASSWORD {}").format(role, sql.Literal(verifier)))
        _step(steps, f"rotate_{kind}_password")


def _grant_membership(connection: Connection, steps: list[str], owner: sql.Identifier) -> None:
    """On PG16 the admin needs the right to SET ROLE to the owner to create its schema."""
    if int(_scalar(connection, "SELECT current_setting('server_version_num')::int")) < PG16:
        return
    has_set = _scalar(connection, "SELECT pg_has_role(current_user, :r, 'SET')", r=_plain(owner))
    if not has_set:
        _ddl(connection, sql.SQL("GRANT {} TO CURRENT_USER WITH SET TRUE").format(owner))
        _step(steps, "grant_owner_membership")


def _ensure_schema(
    connection: Connection,
    steps: list[str],
    device_id: str,
    owner: sql.Identifier,
    superuser: bool,
) -> None:
    current = _scalar(
        connection,
        "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = :s",
        s=schema_name(device_id),
    )
    if current is None:
        if not superuser:
            _grant_membership(connection, steps, owner)
        statement = sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}")
        _ddl(connection, statement.format(quoted_schema_name(device_id), owner))
        _step(steps, "create_schema")
    elif current != _plain(owner):
        raise SetupError("the schema has another owner; nothing was changed")


def _grant_privileges(
    connection: Connection,
    steps: list[str],
    device_id: str,
    owner: sql.Identifier,
    app: sql.Identifier,
) -> None:
    schema = quoted_schema_name(device_id)
    database = sql.Identifier(_scalar(connection, "SELECT current_database()"))
    dml, seq = "SELECT, INSERT, UPDATE, DELETE", "USAGE, SELECT, UPDATE"
    default = "ALTER DEFAULT PRIVILEGES FOR ROLE {o} IN SCHEMA {s} GRANT %s ON %s TO {a}"
    existing = "GRANT %s ON ALL %s IN SCHEMA {s} TO {a}"
    statements = [
        default % (dml, "TABLES"),
        default % (seq, "SEQUENCES"),
        "GRANT USAGE ON SCHEMA {s} TO {a}",
        existing % (dml, "TABLES"),
        existing % (seq, "SEQUENCES"),
    ]
    for template in statements:
        _ddl(connection, sql.SQL(template).format(o=owner, s=schema, a=app))
    for role in (owner, app):
        _ddl(connection, sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
    _revoke_audit_writes(connection, device_id, app)
    _step(steps, "grant_privileges")


def _revoke_audit_writes(connection: Connection, device_id: str, app: sql.Identifier) -> None:
    """Take UPDATE, DELETE, TRUNCATE and TRIGGER on admin_audit back after the blanket DML grant."""
    qualified = f"{schema_name(device_id)}.admin_audit"
    if _scalar(connection, "SELECT to_regclass(:t)", t=qualified) is None:
        return  # first run: migration 0003 has not created the table yet
    statement = "REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON {s}.admin_audit FROM {a}"
    _ddl(connection, sql.SQL(statement).format(s=quoted_schema_name(device_id), a=app))
    for privilege in ("DELETE", "UPDATE", "TRUNCATE", "TRIGGER"):
        query = f"SELECT has_table_privilege(:r, :t, '{privilege}')"
        if _scalar(connection, query, r=app_role_name(device_id), t=qualified):
            raise SetupError(f"the app role may still {privilege.lower()} admin_audit")


def _alter_role_settings(
    connection: Connection,
    steps: list[str],
    device_id: str,
    owner: sql.Identifier,
    app: sql.Identifier,
) -> None:
    schema = quoted_schema_name(device_id)
    template = sql.SQL("ALTER ROLE {} SET {} = {}")
    for role in (owner, app):
        _ddl(connection, template.format(role, sql.SQL("search_path"), schema))
    for name, value in APP_TIMEOUTS:
        _ddl(connection, template.format(app, sql.SQL(name), sql.Literal(value)))
    _step(steps, "alter_role_settings")


def _apply(
    connection: Connection, settings: SetupSettings, superuser: bool, rotate: bool, encrypt: Encrypt
) -> list[str]:
    steps: list[str] = []
    owner, app = owner_role(settings.device_id), app_role(settings.device_id)
    _ensure_role(connection, steps, encrypt, owner, "owner", _password(settings, True), rotate)
    _ensure_role(connection, steps, encrypt, app, "app", _password(settings, False), rotate)
    _ensure_schema(connection, steps, settings.device_id, owner, superuser)
    _grant_privileges(connection, steps, settings.device_id, owner, app)
    _alter_role_settings(connection, steps, settings.device_id, owner, app)
    return steps


def _set_work_timeouts(connection: Connection) -> None:
    connection.execute(text(f"SET LOCAL lock_timeout = '{WORK_LOCK_TIMEOUT}'"))
    connection.execute(text(f"SET LOCAL statement_timeout = '{WORK_STATEMENT_TIMEOUT}'"))


def _run_locked(
    connection: Connection,
    settings: SetupSettings,
    superuser: bool,
    rotate: bool,
    encrypt: Encrypt,
    waits: tuple[float, float],
) -> list[str]:
    schema = schema_name(settings.device_id)
    try:
        acquire_lock(connection, schema, *waits)
    except LockTimeoutError:
        raise SetupError("timed out waiting for the setup lock") from None
    try:
        connection.commit()
        _set_work_timeouts(connection)
        steps = _apply(connection, settings, superuser, rotate, encrypt)
        connection.commit()
        return steps
    finally:
        release_lock(connection, schema)


def setup_instance(
    settings: SetupSettings,
    *,
    rotate_passwords: bool = False,
    lock_wait_seconds: float = LOCK_WAIT_SECONDS,
    poll_seconds: float = LOCK_POLL_SECONDS,
    connect: Connect = _connect,
    encrypt: Encrypt = _scram,
) -> list[str]:
    """Create or check the roles, schema and grants of one instance. Returns the step names run."""
    schema_name(settings.device_id)  # ValueError for an invalid DEVICE_ID, before any connection
    if settings.admin_database_url is None:
        raise SetupError("OTA_ADMIN_DATABASE_URL is not set")
    try:
        connection = connect(settings)
    except Exception:
        raise SetupError("cannot connect to the database") from None
    try:
        superuser = _check_createrole(connection)
        waits = (lock_wait_seconds, poll_seconds)
        return _run_locked(connection, settings, superuser, rotate_passwords, encrypt, waits)
    except SetupError:
        raise
    except Exception:
        log.error("role and schema setup failed")
        raise SetupError("role and schema setup failed") from None
    finally:
        connection.close()
