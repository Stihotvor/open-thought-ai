"""Audit trace of a purge (migration 0005) against a real Postgres 16.

Skipped without OTA_TEST_DATABASE_URL.
"""

import logging

import pytest
from sqlalchemy import Engine, text

from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.engine import connect
from ota_server.db.migrate import migrate
from ota_server.db.names import schema_name
from ota_server.db.retention import RetentionResult
from ota_server.db.settings import DbSettings

from .pg_support import AppInstance, owner_exec, purge_once, refused, seed_audit


def trace_rows(app_instance: AppInstance) -> list[dict[str, int]]:
    conn = connect(app_instance.app)
    try:
        rows = conn.execute(
            text(
                f"SELECT detail FROM {app_instance.schema}.admin_audit "
                "WHERE event = 'audit_purge' ORDER BY id"
            )
        ).scalars()
        return list(rows)
    finally:
        conn.close()


def test_purge_leaves_one_trace_row_with_days_and_count(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 7, 400)
    assert purge_once(app_instance) == 7
    assert trace_rows(app_instance) == [{"days": 365, "effective_days": 365, "deleted": 7}]


def test_purge_that_deletes_nothing_leaves_no_trace(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 3, 10)
    assert purge_once(app_instance) == 0
    assert trace_rows(app_instance) == []


def test_dry_run_leaves_no_trace(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 3, 400)
    assert run_audit_retention(app_instance.app, dry_run=True) == RetentionResult("ok", 3)
    assert trace_rows(app_instance) == []


def test_thief_scenario_lower_the_age_purge_leaves_a_trace_and_a_warning(
    app_instance: AppInstance, caplog: pytest.LogCaptureFixture
) -> None:
    seed_audit(app_instance, 3, 400)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 3)
    seed_audit(app_instance, 4, 40)
    owner_exec(app_instance, f"UPDATE {app_instance.schema}.settings SET audit_retention_days = 30")
    with caplog.at_level(logging.WARNING):
        assert run_audit_retention(app_instance.app) == RetentionResult("ok", 4)
    assert trace_rows(app_instance)[-1] == {"days": 30, "effective_days": 30, "deleted": 4}
    assert "retention days changed since the last purge: 365 -> 30" in caplog.text


def test_trace_rows_survive_later_purges(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 2, 400)
    purge_once(app_instance)
    purge_once(app_instance)
    assert len(trace_rows(app_instance)) == 1


def test_app_role_cannot_forge_or_delete_a_trace_row_or_create_a_trigger(
    app_instance: AppInstance,
) -> None:
    schema = app_instance.schema
    conn = connect(app_instance.app)
    try:
        assert refused(conn, f"DELETE FROM {schema}.admin_audit WHERE event = 'audit_purge'")
        assert refused(
            conn,
            f"CREATE TRIGGER t BEFORE INSERT ON {schema}.admin_audit "
            "FOR EACH ROW EXECUTE FUNCTION pg_catalog.suppress_redundant_updates_trigger()",
        )
    finally:
        conn.close()


def test_downgrade_removes_trace_rows_and_restores_0004(
    settings: DbSettings, admin_engine: Engine
) -> None:
    schema = schema_name(settings.device_id)
    migrate(settings)
    with admin_engine.begin() as conn:
        conn.execute(
            text(
                f'INSERT INTO "{schema}".admin_audit (event, detail) '
                "VALUES ('audit_purge', '{}')"
            )
        )
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0007 -> 0006
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0006 -> 0005
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0005 -> 0004
    with admin_engine.connect() as conn:
        left = conn.execute(
            text(f"SELECT count(*) FROM \"{schema}\".admin_audit WHERE event = 'audit_purge'")
        ).scalar_one()
    assert left == 0
    migrate(settings)
