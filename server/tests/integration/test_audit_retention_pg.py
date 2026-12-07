"""purge_admin_audit and run_audit_retention against a real Postgres 16.

Skipped without OTA_TEST_DATABASE_URL.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from pg_support import AppInstance
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.engine import connect
from ota_server.db.migrate import migrate
from ota_server.db.names import schema_name
from ota_server.db.retention import RetentionResult, run_retention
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
                text(
                    f"SELECT count(*) FROM {app_instance.schema}.admin_audit "
                    "WHERE event <> 'audit_purge'"
                )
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
        events = conn.execute(
            text(
                f"SELECT event FROM {app_instance.schema}.admin_audit WHERE event <> 'audit_purge'"
            )
        ).all()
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
    migrate(settings, downgrade=True, allow_downgrade=True)  # 0005 first, then 0004
    assert _scalar(admin_engine, fn_sql) is False
    assert _scalar(admin_engine, col_sql) == 0
    migrate(settings)
    assert _scalar(admin_engine, fn_sql) is True
    assert _scalar(admin_engine, col_sql) == 1


# --- QA cases ---


def _owner_scalar(app_instance: AppInstance, sql: str) -> object:
    conn = connect(app_instance.owner)
    try:
        return conn.execute(text(sql)).scalar_one()
    finally:
        conn.close()


def _set_days(app_instance: AppInstance, days: int) -> None:
    owner_exec(
        app_instance, f"UPDATE {app_instance.schema}.settings SET audit_retention_days = {days}"
    )


def _seed_conversations(app_instance: AppInstance, n: int, age_days: int) -> None:
    owner_exec(
        app_instance,
        f"INSERT INTO {app_instance.schema}.conversation (started_at, ended_at) "
        f"SELECT now() - interval '{age_days} days', now() - interval '{age_days} days' "
        f"FROM generate_series(1, {n})",
    )


def _old_count(app_instance: AppInstance, days: int) -> int:
    sql = (
        f"SELECT count(*) FROM {app_instance.schema}.admin_audit "
        f"WHERE ts < now() - make_interval(days => {days})"
    )
    return int(str(_owner_scalar(app_instance, sql)))


def test_qa001_old_rows_deleted_through_the_run(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 40, 400)
    seed_audit(app_instance, 60, 10)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 40)
    assert _old_count(app_instance, 365) == 0
    assert count_rows(app_instance) == 60


def test_qa006_empty_table(app_instance: AppInstance) -> None:
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 0)


def test_qa010_setting_changed_between_runs(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 10, 100)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 0)
    _set_days(app_instance, 90)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 10)
    assert count_rows(app_instance) == 0


def test_qa011_settings_row_missing(
    app_instance: AppInstance, caplog: pytest.LogCaptureFixture
) -> None:
    seed_audit(app_instance, 10, 400)
    owner_exec(app_instance, f"DELETE FROM {app_instance.schema}.settings")
    with caplog.at_level(logging.WARNING):
        result = run_audit_retention(app_instance.app)
    assert result == RetentionResult("skipped", 0)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert count_rows(app_instance) == 10


def test_qa012_order_by_time_not_id(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 1, 5)  # id 1, newer
    seed_audit(app_instance, 1, 400)  # id 2, older
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 1)
    ids = _owner_scalar(
        app_instance,
        f"SELECT array_agg(id) FROM {app_instance.schema}.admin_audit WHERE event <> 'audit_purge'",
    )
    first = _owner_scalar(
        app_instance,
        f"SELECT min(id) FROM {app_instance.schema}.admin_audit WHERE event <> 'audit_purge'",
    )
    assert ids == [first]
    assert _owner_scalar(
        app_instance,
        f"SELECT ts > now() - interval '6 days' FROM {app_instance.schema}.admin_audit "
        "WHERE event <> 'audit_purge'",
    )


def test_qa013_two_concurrent_runs(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 1500, 400)
    barrier = threading.Barrier(2)

    def worker() -> RetentionResult:
        barrier.wait()
        return run_audit_retention(app_instance.app)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [f.result() for f in [pool.submit(worker), pool.submit(worker)]]
    assert all(r.status in ("ok", "busy") for r in results)
    sweep = run_audit_retention(app_instance.app)  # picks up what a busy run left
    assert sweep.status == "ok"
    assert sum(r.deleted for r in results) + sweep.deleted == 1500
    assert count_rows(app_instance) == 0


def test_qa015_crafted_batch_arguments(app_instance: AppInstance) -> None:
    seed_audit(app_instance, 5, 100)
    seed_audit(app_instance, 1200, 400)
    deleted: list[int] = []
    conn = connect(app_instance.app)
    try:
        for batch in (0, -5, 100000):
            sql = f"SELECT {app_instance.schema}.purge_admin_audit({batch}, false)"
            deleted.append(int(conn.execute(text(sql)).scalar_one()))
            conn.commit()
    finally:
        conn.close()
    assert all(d <= 500 for d in deleted)
    assert (
        _owner_scalar(
            app_instance,
            f"SELECT count(*) FROM {app_instance.schema}.admin_audit "
            "WHERE ts > now() - interval '101 days' AND event <> 'audit_purge'",
        )
        == 5
    )
    assert count_rows(app_instance) == 1205 - sum(deleted)


def test_qa016_conversation_and_audit_phases(app_instance: AppInstance) -> None:
    _seed_conversations(app_instance, 30, 400)
    seed_audit(app_instance, 30, 400)
    assert run_retention(app_instance.app) == RetentionResult("ok", 30)
    assert run_audit_retention(app_instance.app) == RetentionResult("ok", 30)


def test_qa020_migration_without_app_role(settings: DbSettings, admin_engine: Engine) -> None:
    migrate(settings)
    schema = schema_name(settings.device_id)
    sql = f"SELECT count(*) FROM pg_roles WHERE rolname = '{schema}_app'"
    assert _scalar(admin_engine, sql) == 0
    fn = f"to_regprocedure('\"{schema}\".purge_admin_audit(integer,boolean)') IS NOT NULL"
    assert _scalar(admin_engine, f"SELECT {fn}") is True


def test_qa023_setting_range(app_instance: AppInstance) -> None:
    for bad in (29, 3651):
        with pytest.raises(IntegrityError):
            _set_days(app_instance, bad)
    for good in (30, 3650):
        _set_days(app_instance, good)
        assert (
            _owner_scalar(
                app_instance, f"SELECT audit_retention_days FROM {app_instance.schema}.settings"
            )
            == good
        )


def test_qa024_default_is_365(app_instance: AppInstance) -> None:
    assert (
        _owner_scalar(
            app_instance, f"SELECT audit_retention_days FROM {app_instance.schema}.settings"
        )
        == 365
    )


def test_qa031_other_role_cannot_execute(
    app_instance: AppInstance,
    role_url: Callable[[str, str], str],
    temp_role: Callable[[str], tuple[str, str]],
) -> None:
    name, password = temp_role("NOSUPERUSER")
    url = role_url(name, password)
    other = DbSettings(device_id=app_instance.app.device_id, database_url=url)  # type: ignore[arg-type]
    conn = connect(other)
    try:
        assert _refused(conn, PURGE.format(schema=app_instance.schema))
    finally:
        conn.close()


def test_qa021_function_dropped(
    app_instance: AppInstance, caplog: pytest.LogCaptureFixture
) -> None:
    _seed_conversations(app_instance, 20, 400)
    seed_audit(app_instance, 5, 400)
    owner_exec(
        app_instance, f"DROP FUNCTION {app_instance.schema}.purge_admin_audit(integer, boolean)"
    )
    conversations = run_retention(app_instance.app)
    with caplog.at_level(logging.ERROR):
        audit = run_audit_retention(app_instance.app)
    assert conversations == RetentionResult("ok", 20)
    assert audit.status == "failed"
    assert any("ProgrammingError" in r.getMessage() for r in caplog.records)


# --- audit trace of a purge (migration 0005) ---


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
        assert _refused(conn, f"DELETE FROM {schema}.admin_audit WHERE event = 'audit_purge'")
        assert _refused(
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
    migrate(settings, downgrade=True, allow_downgrade=True)
    with admin_engine.connect() as conn:
        left = conn.execute(
            text(f"SELECT count(*) FROM \"{schema}\".admin_audit WHERE event = 'audit_purge'")
        ).scalar_one()
    assert left == 0
    migrate(settings)
