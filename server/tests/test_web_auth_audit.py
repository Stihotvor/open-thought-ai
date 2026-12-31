"""Admin login T3: AuditWriter and migration 0003 with a fake connection opener."""

import importlib.util
import logging
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Connection

from ota_server.db.engine import PACKAGE_DIR
from ota_server.db.settings import DbSettings
from ota_server.web.auth_audit import DETAIL_KEYS, EVENTS, AuditWriter


class FakeConn:
    def __init__(self, fail: Exception | None = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.committed = False
        self.closed = False
        self.fail = fail

    def execute(self, statement: Any, params: Any = None) -> None:
        if self.fail is not None and "INSERT" in str(statement):
            raise self.fail
        self.calls.append((str(statement), params))

    def commit(self) -> None:
        self.committed = True

    def close(self) -> None:
        self.closed = True


class BoomError(Exception):
    pass


def with_url() -> DbSettings:
    return DbSettings(device_id="test", database_url="postgresql://u:SECRETPW@h/d")  # type: ignore[arg-type]


def writer(conn: FakeConn) -> AuditWriter:
    return AuditWriter(lambda s: cast(Connection, conn), with_url())


def insert_params(conn: FakeConn) -> dict[str, Any]:
    inserts = [p for sql, p in conn.calls if "INSERT INTO admin_audit" in sql]
    assert len(inserts) == 1
    return cast(dict[str, Any], inserts[0])


def test_record_inserts_and_commits() -> None:
    conn = FakeConn()
    writer(conn).record("login_failed", "203.0.113.7", {"reason": "bad_password"})
    params = insert_params(conn)
    assert params["event"] == "login_failed"
    assert params["ip"] == "203.0.113.7"
    assert params["detail"] == '{"reason": "bad_password"}'
    assert conn.committed and conn.closed


def test_sql_has_no_schema_name() -> None:
    conn = FakeConn()
    writer(conn).record("logout", None)
    assert all("ota_" not in sql for sql, _ in conn.calls)
    assert insert_params(conn)["ip"] is None
    assert insert_params(conn)["detail"] == "{}"


def test_detail_keys_are_limited_and_values_typed() -> None:
    conn = FakeConn()
    detail = {"reason": "x", "locked_for": 60, "password": "hunter2", "flag": True}
    writer(conn).record("lockout", "::1", cast(Any, detail))
    sent = insert_params(conn)["detail"]
    assert "hunter2" not in sent and "flag" not in sent
    assert set(DETAIL_KEYS) == {
        "reason", "locked_for", "keys", "tool_id", "count", "ips", "since", "until", "deleted",
        "server", "tools",
    }  # fmt: skip
    assert '"locked_for": 60' in sent


def test_non_scalar_detail_value_is_dropped() -> None:
    conn = FakeConn()
    writer(conn).record("lockout", None, cast(Any, {"reason": ["a"], "locked_for": True}))
    assert insert_params(conn)["detail"] == "{}"


def test_bad_ip_is_stored_as_null() -> None:
    conn = FakeConn()
    writer(conn).record("login_ok", "not-an-ip")
    assert insert_params(conn)["ip"] is None


def test_unknown_event_is_not_written(caplog: pytest.LogCaptureFixture) -> None:
    conn = FakeConn()
    with caplog.at_level(logging.WARNING):
        writer(conn).record("session_expired", "10.0.0.1")
    assert conn.calls == []
    assert "audit event=session_expired" in caplog.text


def test_no_database_url_logs_and_does_not_raise(caplog: pytest.LogCaptureFixture) -> None:
    def opener(settings: DbSettings) -> Connection:
        raise AssertionError("must not open")

    with caplog.at_level(logging.WARNING):
        AuditWriter(opener, DbSettings(device_id="test")).record("login_ok", "10.0.0.1")
    assert "audit event=login_ok ip=10.0.0.1" in caplog.text


def test_open_error_is_logged_by_class_name_only(caplog: pytest.LogCaptureFixture) -> None:
    def opener(settings: DbSettings) -> Connection:
        raise BoomError("postgresql://u:SECRETPW@h/d")

    with caplog.at_level(logging.WARNING):
        AuditWriter(opener, with_url()).record("login_failed", "10.0.0.1", {"reason": "x"})
    assert "audit event=login_failed ip=10.0.0.1" in caplog.text
    assert "BoomError" in caplog.text
    assert "SECRETPW" not in caplog.text


def test_insert_error_closes_and_does_not_raise(caplog: pytest.LogCaptureFixture) -> None:
    conn = FakeConn(fail=BoomError("secret detail"))
    with caplog.at_level(logging.WARNING):
        writer(conn).record("csrf_rejected", None)
    assert conn.closed and not conn.committed
    assert "BoomError" in caplog.text and "secret detail" not in caplog.text


def test_events_match_the_decision() -> None:
    assert set(EVENTS) == {
        "login_ok", "login_failed", "lockout", "logout",
        "reauth_ok", "reauth_failed", "csrf_rejected",
        "settings_changed", "token_regenerated", "tool_deleted", "admin_unlocked",
        "history_deleted",
        "mcp_server_added", "mcp_server_changed", "mcp_server_deleted", "mcp_tools_changed",
    }  # fmt: skip


def load_migration() -> Any:
    path = Path(PACKAGE_DIR) / "migrations" / "versions" / "0003_admin_audit.py"
    spec = importlib.util.spec_from_file_location("migration_0003", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_sql_shape() -> None:
    module = load_migration()
    assert (module.revision, module.down_revision) == ("0003", "0002")
    text = " ".join(module.UPGRADE_STATEMENTS)
    assert "CREATE TABLE admin_audit" in text and "ota_" not in text
    assert "bigserial" in text and "inet" in text and "jsonb" in text
    for event in EVENTS[:7]:  # the events of this migration; 0006 adds the rest
        assert f"'{event}'" in text
    assert "(ts)" in text
    assert "REVOKE UPDATE, DELETE, TRUNCATE" in text
    assert module.DOWNGRADE_STATEMENTS == ("DROP TABLE IF EXISTS admin_audit",)
