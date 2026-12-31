"""0003_admin_audit against a real Postgres: the app role can INSERT and SELECT only."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from ota_server.db.migrate import migrate
from ota_server.db.names import schema_name
from ota_server.db.settings import DbSettings
from ota_server.web.auth_audit import AuditWriter

from .pg_support import AppInstance


def table_exists(engine: Engine, settings: DbSettings) -> bool:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT 1 FROM pg_tables WHERE schemaname = :s AND tablename = 'admin_audit'"),
            {"s": schema_name(settings.device_id)},
        ).first()
    return row is not None


def test_downgrade_drops_and_upgrade_restores(settings: DbSettings, admin_engine: Engine) -> None:
    migrate(settings)
    assert table_exists(admin_engine, settings)
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0007 -> 0006
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0006 -> 0005
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0005 -> 0004
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0004 -> 0003
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0003 -> 0002
    assert not table_exists(admin_engine, settings)
    migrate(settings)
    assert table_exists(admin_engine, settings)


def test_app_role_can_insert_and_select_only(app_instance: AppInstance) -> None:
    """QA-140: the app role gets no UPDATE, DELETE or TRUNCATE; INSERT and SELECT work."""
    from ota_server.db.engine import connect

    writer = AuditWriter(connect, app_instance.app)
    writer.record("login_ok", "203.0.113.7", {"reason": "ok"})
    schema = app_instance.schema
    conn = connect(app_instance.app)
    try:
        row = conn.execute(text(f"SELECT event, host(client_ip) FROM {schema}.admin_audit")).one()
        assert tuple(row) == ("login_ok", "203.0.113.7")
        conn.rollback()
        for sql in (
            f"UPDATE {schema}.admin_audit SET event = 'logout'",
            f"DELETE FROM {schema}.admin_audit",
            f"TRUNCATE {schema}.admin_audit",
        ):
            with pytest.raises(ProgrammingError):
                conn.execute(text(sql))
            conn.rollback()
    finally:
        conn.close()


def test_check_constraint_rejects_unknown_event(settings: DbSettings, admin_engine: Engine) -> None:
    """QA-141: the database rejects an unknown event name."""
    migrate(settings)
    schema = schema_name(settings.device_id)
    with admin_engine.connect() as conn, pytest.raises(Exception, match="ck_admin_audit_event"):
        conn.execute(text(f"INSERT INTO \"{schema}\".admin_audit (event) VALUES ('nope')"))
