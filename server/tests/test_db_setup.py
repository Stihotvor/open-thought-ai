"""setup_instance with an injected fake connection (no Postgres)."""

import logging
from typing import Any

import psycopg.errors
import pytest
from pydantic import SecretStr
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from ota_server.db.setup import SetupError, setup_instance

MARKER = "pw-MARKER-9f3a"
GOOD_FLAGS = (False, False, False, False, False, True, False)


class FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar(self) -> Any:
        return self.value[0] if isinstance(self.value, tuple) else self.value

    def first(self) -> Any:
        return self.value


class FakeConnection:
    """Records statements. `answers` maps a SQL fragment to the row it returns."""

    def __init__(self, **overrides: Any) -> None:
        self.events: list[str] = []
        self.fail_on: str | None = None
        self.answers: dict[str, Any] = {
            "rolsuper OR rolcreaterole": (True, False),  # admin: CREATEROLE, not superuser
            "pg_try_advisory_lock": True,
            "server_version_num": 160000,
            "FROM pg_roles WHERE rolname": None,
            "pg_auth_members": None,
            "FROM pg_namespace": None,
            "pg_has_role": False,
            "current_database": "appdb",
        }
        self.answers.update(overrides)

    def _run(self, label: str, statement: str) -> FakeResult:
        self.events.append(f"{label}: {statement}")
        if self.fail_on and self.fail_on in statement:
            raise DBAPIError(statement, None, psycopg.errors.SyntaxError(f"boom {MARKER}"), False)
        for fragment, row in self.answers.items():
            if fragment in statement:
                return FakeResult(row)
        return FakeResult(None)

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        return self._run("query", str(statement))

    def exec_driver_sql(self, statement: str) -> FakeResult:
        return self._run("ddl", statement)

    def commit(self) -> None:
        self.events.append("commit")

    def rollback(self) -> None:
        self.events.append("rollback")

    def close(self) -> None:
        self.events.append("close")

    def ddl(self) -> list[str]:
        return [e[5:] for e in self.events if e.startswith("ddl: ")]

    def index(self, fragment: str) -> int:
        return next(i for i, e in enumerate(self.events) if fragment in e)


class Settings:
    device_id = "kitchen"
    admin_database_url: SecretStr | None = SecretStr("postgresql://admin:" + MARKER + "@h/db")
    owner_db_password = SecretStr(MARKER + "-owner")
    app_db_password = SecretStr(MARKER + "-app")


def fake_encrypt(_conn: Any, password: str, role: str) -> str:
    return f"SCRAM-SHA-256$4096:salt${len(password)}:{role}"


def run(conn: FakeConnection, **kw: Any) -> list[str]:
    def connect(_settings: Any) -> Connection:
        return conn  # type: ignore[return-value]

    return setup_instance(Settings(), connect=connect, encrypt=fake_encrypt, **kw)  # type: ignore[arg-type]


def test_check_order() -> None:
    conn = FakeConnection()
    run(conn)
    lock = conn.index("pg_try_advisory_lock")
    assert conn.index("rolsuper OR rolcreaterole") < lock
    assert conn.index("rolcanlogin") > lock
    assert conn.index("FROM pg_namespace") > lock
    assert conn.events[-1] == "close"
    assert "pg_advisory_unlock" in conn.events[-2]
    assert "commit" in conn.events[lock + 1 :]


def test_missing_createrole() -> None:
    conn = FakeConnection(**{"rolsuper OR rolcreaterole": (False, False)})
    with pytest.raises(SetupError, match="CREATEROLE"):
        run(conn)
    assert not any("advisory" in e for e in conn.events)
    assert conn.ddl() == []


def test_superuser_passes_createrole_check() -> None:
    conn = FakeConnection(**{"rolsuper OR rolcreaterole": (True, True)})
    run(conn)
    assert any("CREATE SCHEMA" in s for s in conn.ddl())


def test_no_admin_url() -> None:
    class NoUrl(Settings):
        admin_database_url = None

    with pytest.raises(SetupError):
        setup_instance(NoUrl(), connect=lambda _s: FakeConnection())  # type: ignore[arg-type,return-value]


def test_connect_failure_is_fixed_message() -> None:
    def connect(_s: Any) -> Connection:
        raise OSError(MARKER)

    with pytest.raises(SetupError) as info:
        setup_instance(Settings(), connect=connect)  # type: ignore[arg-type]
    assert MARKER not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_create_from_empty() -> None:
    conn = FakeConnection()
    steps = run(conn)
    ddl = "\n".join(conn.ddl())
    assert 'CREATE ROLE "ota_kitchen_owner" LOGIN NOSUPERUSER NOCREATEDB' in ddl
    assert "NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT" in ddl
    assert 'CREATE ROLE "ota_kitchen_app" LOGIN' in ddl
    assert 'CREATE SCHEMA "ota_kitchen" AUTHORIZATION "ota_kitchen_owner"' in ddl
    assert 'ALTER DEFAULT PRIVILEGES FOR ROLE "ota_kitchen_owner" IN SCHEMA "ota_kitchen"' in ddl
    assert 'GRANT USAGE ON SCHEMA "ota_kitchen" TO "ota_kitchen_app"' in ddl
    assert 'GRANT CONNECT ON DATABASE "appdb" TO "ota_kitchen_owner"' in ddl
    assert 'GRANT CONNECT ON DATABASE "appdb" TO "ota_kitchen_app"' in ddl
    assert 'ALTER ROLE "ota_kitchen_app" SET statement_timeout' in ddl
    assert 'ALTER ROLE "ota_kitchen_app" SET idle_in_transaction_session_timeout' in ddl
    assert 'ALTER ROLE "ota_kitchen_owner" SET search_path' in ddl
    assert 'ALTER ROLE "ota_kitchen_owner" SET statement_timeout' not in ddl
    assert not any("GRANT" in s and "CREATE" in s.split("ON")[0] for s in conn.ddl())
    assert "create_owner_role" in steps and "create_schema" in steps


def test_existing_roles_are_not_created() -> None:
    conn = FakeConnection(**{"FROM pg_roles WHERE rolname": GOOD_FLAGS})
    steps = run(conn)
    assert not any("CREATE ROLE" in s for s in conn.ddl())
    assert "create_owner_role" not in steps


def test_role_with_other_flags_aborts() -> None:
    bad = (False, True, False, False, False, True, False)
    conn = FakeConnection(**{"FROM pg_roles WHERE rolname": bad})
    with pytest.raises(SetupError, match="flags"):
        run(conn)
    assert conn.ddl() == []
    assert "rollback" in conn.events


def test_foreign_schema_owner_aborts() -> None:
    conn = FakeConnection(
        **{"FROM pg_roles WHERE rolname": GOOD_FLAGS, "FROM pg_namespace": "somebody"}
    )
    with pytest.raises(SetupError, match="owner"):
        run(conn)
    assert not any("GRANT" in s for s in conn.ddl())
    assert "rollback" in conn.events


def test_own_schema_is_not_created() -> None:
    conn = FakeConnection(
        **{"FROM pg_roles WHERE rolname": GOOD_FLAGS, "FROM pg_namespace": "ota_kitchen_owner"}
    )
    run(conn)
    assert not any("CREATE SCHEMA" in s for s in conn.ddl())


def test_pg16_membership_grant() -> None:
    conn = FakeConnection()
    steps = run(conn)
    assert 'GRANT "ota_kitchen_owner" TO CURRENT_USER WITH SET TRUE' in "\n".join(conn.ddl())
    assert "grant_owner_membership" in steps
    assert conn.index('GRANT "ota_kitchen_owner" TO') < conn.index("CREATE SCHEMA")


@pytest.mark.parametrize(
    "overrides",
    [
        {"server_version_num": 150000},
        {"rolsuper OR rolcreaterole": (True, True)},
        {"pg_has_role": True},
    ],
)
def test_no_membership_grant(overrides: dict[str, Any]) -> None:
    conn = FakeConnection(**overrides)
    run(conn)
    assert not any("WITH SET TRUE" in s for s in conn.ddl())


def test_passwords_only_on_create_by_default() -> None:
    conn = FakeConnection(**{"FROM pg_roles WHERE rolname": GOOD_FLAGS})
    run(conn)
    assert not any("PASSWORD" in s for s in conn.ddl())


def test_rotate_passwords_uses_verifier() -> None:
    conn = FakeConnection(**{"FROM pg_roles WHERE rolname": GOOD_FLAGS})
    steps = run(conn, rotate_passwords=True)
    pw = [s for s in conn.ddl() if "PASSWORD" in s]
    assert len(pw) == 2
    assert all("'SCRAM-SHA-256$4096:salt$" in s for s in pw)
    assert MARKER not in "\n".join(conn.events)
    assert "rotate_owner_password" in steps


def test_create_sets_verifier_password() -> None:
    conn = FakeConnection()
    run(conn, rotate_passwords=True)
    creates = [s for s in conn.ddl() if "CREATE ROLE" in s]
    assert all("PASSWORD 'SCRAM-SHA-256$" in s for s in creates)
    assert not any(s.startswith("ALTER ROLE") and "PASSWORD" in s for s in conn.ddl())


def test_duplicate_role_backstop() -> None:
    conn = FakeConnection()
    original = conn._run

    def racing(label: str, statement: str) -> FakeResult:
        if "CREATE ROLE" in statement:
            raise DBAPIError(statement, None, psycopg.errors.DuplicateObject("x"), False)
        return original(label, statement)

    conn._run = racing  # type: ignore[method-assign]
    with pytest.raises(SetupError, match="again"):
        run(conn)
    assert "rollback" in conn.events


def test_failure_rolls_back_unlocks_and_hides_details(caplog: pytest.LogCaptureFixture) -> None:
    conn = FakeConnection()
    conn.fail_on = "CREATE SCHEMA"
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SetupError) as info:
        run(conn)
    assert str(info.value) == "role and schema setup failed"
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert conn.index("rollback") < conn.index("pg_advisory_unlock")
    assert conn.events[-1] == "close"


def test_lock_timeout_is_fixed_message() -> None:
    conn = FakeConnection(**{"pg_try_advisory_lock": False})
    with pytest.raises(SetupError, match="lock"):
        run(conn, lock_wait_seconds=0.0, poll_seconds=0.0)
    assert conn.ddl() == []


@pytest.mark.parametrize("fail", [None, "CREATE SCHEMA", "CREATE ROLE"])
def test_no_secrets_anywhere(fail: str | None, caplog: pytest.LogCaptureFixture) -> None:
    conn = FakeConnection()
    conn.fail_on = fail
    caplog.set_level(logging.DEBUG)
    text = ""
    try:
        run(conn, rotate_passwords=True)
    except SetupError as exc:
        text = str(exc) + repr(exc)
    assert MARKER not in text
    assert MARKER not in caplog.text
    assert MARKER not in repr(Settings.owner_db_password)
    assert MARKER not in "\n".join(conn.events)


def test_role_that_is_a_member_of_another_role_aborts() -> None:
    conn = FakeConnection(**{"FROM pg_roles WHERE rolname": GOOD_FLAGS, "pg_auth_members": (1,)})
    with pytest.raises(SetupError, match="unexpected flags; nothing was changed"):
        run(conn)
    assert conn.ddl() == []
    assert "rollback" in conn.events


def test_work_transaction_sets_local_timeouts() -> None:
    conn = FakeConnection()
    run(conn)
    first_commit = conn.events.index("commit")
    lock = conn.index("SET LOCAL lock_timeout = '30s'")
    stmt = conn.index("SET LOCAL statement_timeout = '5min'")
    assert first_commit < lock < conn.index("rolcanlogin")
    assert first_commit < stmt < conn.index("rolcanlogin")


def test_revoke_audit_writes_when_table_exists() -> None:
    conn = FakeConnection(
        **{"to_regclass": "ota_kitchen.admin_audit", "has_table_privilege": False}
    )
    run(conn)
    revoke = conn.index("REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON")
    assert "admin_audit" in conn.events[revoke]
    step = conn.index("ALTER ROLE")
    ddl_between = [e for e in conn.events[revoke + 1 : step] if e.startswith("ddl: ")]
    assert ddl_between == []
    assert revoke > conn.index("GRANT CONNECT ON DATABASE")


def test_no_revoke_when_table_missing() -> None:
    conn = FakeConnection()
    run(conn)
    assert not any("admin_audit" in e for e in conn.events)


def test_setup_error_when_delete_still_granted() -> None:
    conn = FakeConnection(**{"to_regclass": "ota_kitchen.admin_audit", "has_table_privilege": True})
    with pytest.raises(SetupError, match="may still delete"):
        run(conn)


@pytest.mark.parametrize("privilege", ["UPDATE", "TRUNCATE", "TRIGGER"])
def test_setup_error_when_other_write_privilege_still_granted(privilege: str) -> None:
    conn = FakeConnection(
        **{
            "to_regclass": "ota_kitchen.admin_audit",
            f"has_table_privilege(:r, :t, '{privilege}')": True,
        }
    )
    with pytest.raises(SetupError, match=f"may still {privilege.lower()}"):
        run(conn)
