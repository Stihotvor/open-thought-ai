"""purge_admin_audit and run_audit_retention against a real Postgres 16.

Skipped without OTA_TEST_DATABASE_URL.
"""

import pytest
from pg_support import AppInstance
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import ProgrammingError

from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.engine import connect
from ota_server.db.migrate import migrate
from ota_server.db.names import schema_name
from ota_server.db.retention import RetentionResult
from ota_server.db.settings import DbSettings

PURGE = "SELECT {schema}.purge_admin_audit(500, false)"


def seed_audit(app_instance: AppInstance, n: int, age_days: int) -> None:
    """Insert n audit rows of the given age as the owner role."""
    conn = connect(app_instance.owner)
    try:
        conn.execute(
            text(
                f"INSERT INTO {app_instance.schema}.admin_audit (ts, event) "
                "SELECT now() - make_interval(days => :d), 'login_ok' FROM generate_series(1, :n)"
            ),
            {"d": age_days, "n": n},
        )
        conn.commit()
    finally:
        conn.close()


def count_rows(app_instance: AppInstance) -> int:
    conn = connect(app_instance.app)
    try:
        return int(
            conn.execute(
                text(f"SELECT count(*) FROM {app_instance.schema}.admin_audit")
            ).scalar_one()
        )
    finally:
        conn.close()


def purge_once(app_instance: AppInstance) -> int:
    conn = connect(app_instance.app)
    try:
        value = conn.execute(text(PURGE.format(schema=app_instance.schema))).scalar_one()
        conn.commit()
        return int(value)
    finally:
        conn.close()


def owner_exec(app_instance: AppInstance, sql: str) -> None:
    conn = connect(app_instance.owner)
    try:
        conn.execute(text(sql))
        conn.commit()
    finally:
        conn.close()


def test_old_rows_are_deleted_and_newer_stay(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 40, 400)
    seed_audit(app_instance, 5, 31)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 40)
    assert count_rows(app_instance) == 5


def test_second_run_deletes_zero(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 10, 400)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 10)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 0)


@pytest.mark.parametrize(
    ("rows", "expected"),
    [(500, [500, 0]), (501, [500, 1, 0]), (1500, [500, 500, 500, 0])],
)
def test_batch_sizes_by_direct_calls(
    app_instance: AppInstance, rows: int, expected: list[int]
) -> None:
    seed_audit(app_instance, rows, 400)
    results: list[int] = []
    while True:
        results.append(purge_once(app_instance))
        if results[-1] == 0:
            break
    assert results == expected


def test_strict_cutoff(app_instance: AppInstance) -> None:
    conn = connect(app_instance.app)
    try:
        conn.execute(
            text(
                f"INSERT INTO {app_instance.schema}.admin_audit (ts, event) VALUES "
                "(now() - make_interval(days => 365), 'login_ok'), "
                "(now() - make_interval(days => 365) - interval '1 millisecond', 'logout')"
            )
        )
        deleted = conn.execute(text(PURGE.format(schema=app_instance.schema))).scalar_one()
        conn.commit()
    finally:
        conn.close()
    assert deleted == 1
    assert count_rows(app_instance) == 1
    conn = connect(app_instance.owner)
    try:
        events = conn.execute(text(f"SELECT event FROM {app_instance.schema}.admin_audit")).all()
    finally:
        conn.close()
    assert [e[0] for e in events] == ["login_ok"]


def test_floor_keeps_rows_younger_than_30_days(app_instance: AppInstance) -> None:
    owner_exec(
        app_instance,
        f"ALTER TABLE {app_instance.schema}.settings "
        "DROP CONSTRAINT ck_settings_audit_retention_days",
    )
    owner_exec(app_instance, f"UPDATE {app_instance.schema}.settings SET audit_retention_days = 10")
    seed_audit(app_instance, 5, 29)
    assert purge_once(app_instance) == 0
    assert count_rows(app_instance) == 5


def test_thief_lowering_the_setting_keeps_young_rows(app_instance: AppInstance) -> None:
    conn = connect(app_instance.app)
    try:
        conn.execute(text(f"UPDATE {app_instance.schema}.settings SET audit_retention_days = 30"))
        conn.commit()
    finally:
        conn.close()
    seed_audit(app_instance, 4, 29)
    seed_audit(app_instance, 3, 31)
    assert purge_once(app_instance) == 3
    assert count_rows(app_instance) == 4


def _fn(app_instance: AppInstance) -> str:
    return f"to_regprocedure('{app_instance.schema}.purge_admin_audit(integer,boolean)')"


def test_function_owner_definer_and_pinned_search_path(app_instance: AppInstance) -> None:
    conn = connect(app_instance.owner)
    try:
        row = conn.execute(
            text(
                "SELECT pg_get_userbyid(proowner), prosecdef, proconfig FROM pg_proc "
                f"WHERE oid = {_fn(app_instance)}"
            )
        ).one()
    finally:
        conn.close()
    assert row[0] == f"ota_{app_instance.owner.device_id}_owner"
    assert row[1] is True
    assert f"search_path={app_instance.schema.strip('"')}, pg_temp" in row[2]


def test_public_has_no_execute_and_app_role_has(app_instance: AppInstance) -> None:
    conn = connect(app_instance.owner)
    try:
        public = conn.execute(
            text(
                "SELECT count(*) FROM pg_proc, aclexplode(proacl) AS a "
                f"WHERE oid = {_fn(app_instance)} AND a.grantee = 0"
            )
        ).scalar_one()
        acl_set = conn.execute(
            text(f"SELECT proacl IS NOT NULL FROM pg_proc WHERE oid = {_fn(app_instance)}")
        ).scalar_one()
        app_has = conn.execute(
            text(f"SELECT has_function_privilege(:r, {_fn(app_instance)}, 'EXECUTE')"),
            {"r": f"ota_{app_instance.app.device_id}_app"},
        ).scalar_one()
    finally:
        conn.close()
    assert acl_set is True
    assert public == 0
    assert app_has is True


def _refused(conn: Connection, sql: str) -> bool:
    try:
        conn.execute(text(sql))
    except ProgrammingError as exc:
        conn.rollback()
        assert getattr(exc.orig, "sqlstate", None) == "42501", exc
        return True
    conn.rollback()
    return False


def test_setup_migrate_setup_keeps_writes_revoked(app_instance: AppInstance) -> None:
    from ota_server.db.setup import setup_instance

    setup_instance(app_instance.setup_cfg)
    schema = app_instance.schema
    conn = connect(app_instance.app)
    try:
        refused = [
            _refused(conn, f"UPDATE {schema}.admin_audit SET event = 'logout'"),
            _refused(conn, f"DELETE FROM {schema}.admin_audit"),
            _refused(conn, f"TRUNCATE {schema}.admin_audit"),
        ]
    finally:
        conn.close()
    assert refused == [True, True, True]


def test_dry_run_deletes_nothing(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 12, 400)
    seed_audit(app_instance, 3, 31)
    assert run_audit_retention(app_instance.app, dry_run=True) == RetentionResult("ok", 12)
    assert count_rows(app_instance) == 15


def _scalar(engine: Engine, sql: str) -> object:
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def test_downgrade_then_upgrade(settings: DbSettings, admin_engine: Engine) -> None:
    schema = schema_name(settings.device_id)
    fn_sql = (
        f"SELECT to_regprocedure('\"{schema}\".purge_admin_audit(integer,boolean)') IS NOT NULL"
    )
    col_sql = (
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = "
        f"'{schema}' AND table_name = 'settings' AND column_name = 'audit_retention_days'"
    )
    migrate(settings)
    assert _scalar(admin_engine, fn_sql) is True
    assert _scalar(admin_engine, col_sql) == 1
    migrate(settings, downgrade=True, allow_downgrade=True)
    assert _scalar(admin_engine, fn_sql) is False
    assert _scalar(admin_engine, col_sql) == 0
    migrate(settings)
    assert _scalar(admin_engine, fn_sql) is True
    assert _scalar(admin_engine, col_sql) == 1
