"""run_retention against a real Postgres 16: batches, cutoff, cascade, lock, plan, budget.

Each test sets up one instance (roles, schema, migrations), seeds rows as the admin, then runs
run_retention as the app role (statement_timeout=10s). Skipped without OTA_TEST_DATABASE_URL.
"""

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

import pytest
from pydantic import SecretStr
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from ota_server.db.batch_loop import LOCK_SQL
from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name, schema_name
from ota_server.db.retention import (
    AGE,
    CUTOFF_SQL,
    DELETE_SQL,
    LOCK_SUFFIX,
    OLD,
    RetentionResult,
    run_retention,
)
from ota_server.db.settings import DbSettings
from ota_server.db.setup import setup_instance
from ota_server.db.setup_settings import SetupSettings

Urls = Callable[[str, str], str]
RETENTION_DAYS = 90  # the seeded default of settings.retention_days
OLD_DAYS = 200
NEW_DAYS = 1


@dataclass
class Instance:
    settings: DbSettings  # the app role
    schema: str  # quoted schema name
    app_url: str


def _drop_roles(engine: Engine, device_id: str) -> None:
    with engine.connect() as conn:
        for kind in ("app", "owner"):
            role = f"ota_{device_id}_{kind}"
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
                conn.execute(text(f'DROP OWNED BY "{role}" CASCADE'))
                conn.execute(text(f'DROP ROLE "{role}"'))


@pytest.fixture
def instance(
    admin_url: str, admin_engine: Engine, device_id: str, role_url: Urls
) -> Iterator[Instance]:
    owner_pw, app_pw = uuid.uuid4().hex, uuid.uuid4().hex
    cfg = SetupSettings(
        device_id=device_id,
        admin_database_url=SecretStr(admin_url),
        owner_db_password=SecretStr(owner_pw),
        app_db_password=SecretStr(app_pw),
    )
    try:
        setup_instance(cfg)
        owner_url = role_url(f"ota_{device_id}_owner", owner_pw)
        migrate(DbSettings(device_id=device_id, database_url=owner_url))  # type: ignore[arg-type]
        app_url = role_url(f"ota_{device_id}_app", app_pw)
        app = DbSettings(device_id=device_id, database_url=app_url)  # type: ignore[arg-type]
        yield Instance(app, quoted_schema_name(device_id).as_string(), app_url)
    finally:
        _drop_roles(admin_engine, device_id)


# --- helpers ---


def seed(
    engine: Engine, inst: Instance, n: int, age_days: int, ended: bool = True, turns: int = 0
) -> None:
    """Insert n conversations aged age_days. With turns > 0 every conversation gets that many."""
    ended_sql = "t + interval '1 hour'" if ended else "NULL"
    with engine.connect() as conn:
        conn.execute(
            text(
                f"INSERT INTO {inst.schema}.conversation (started_at, ended_at) "
                f"SELECT t, {ended_sql} FROM (SELECT now() - make_interval(days => :age) "
                "AS t FROM generate_series(1, CAST(:n AS integer))) s"
            ),
            {"age": age_days, "n": n},
        )
        if turns:
            add_turns(conn, inst, turns)


def add_turns(conn: Connection, inst: Instance, per_conversation: int) -> None:
    conn.execute(
        text(
            f"INSERT INTO {inst.schema}.turn (conversation_id, role, content) "
            f"SELECT c.id, 'user', 'x' FROM {inst.schema}.conversation c "
            "CROSS JOIN generate_series(1, CAST(:k AS integer)) "
            f"WHERE NOT EXISTS (SELECT 1 FROM {inst.schema}.turn t WHERE t.conversation_id = c.id)"
        ),
        {"k": per_conversation},
    )


def scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def old_count(engine: Engine, inst: Instance) -> int:
    sql = (
        f"SELECT count(*) FROM {inst.schema}.conversation "
        f"WHERE {AGE} < now() - make_interval(days => {RETENTION_DAYS})"
    )
    return int(scalar(engine, sql))


def total_count(engine: Engine, inst: Instance) -> int:
    return int(scalar(engine, f"SELECT count(*) FROM {inst.schema}.conversation"))


class Spy:
    """Wraps a Connection: records DELETE row counts and commits, can pin the cutoff."""

    def __init__(self, conn: Connection, fixed_cutoff: datetime | None = None) -> None:
        self._conn = conn
        self._fixed = fixed_cutoff
        self.batches: list[int] = []
        self.commits = 0

    def execute(self, statement: Any, params: Any = None) -> Any:
        sql = getattr(statement, "text", str(statement))
        if self._fixed is not None and sql == CUTOFF_SQL:
            return self._conn.execute(text("SELECT CAST(:t AS timestamptz)"), {"t": self._fixed})
        result = self._conn.execute(statement, params)
        if sql == DELETE_SQL:
            self.batches.append(result.rowcount)
        return result

    def commit(self) -> None:
        self.commits += 1
        self._conn.commit()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def run_spied(
    inst: Instance, batch: int = 500, fixed: datetime | None = None
) -> tuple[RetentionResult, Spy]:
    spies: list[Spy] = []

    def connect(settings: DbSettings) -> Connection:
        from ota_server.db.engine import connect as real_connect

        spy = Spy(real_connect(settings), fixed)
        spies.append(spy)
        return cast(Connection, spy)

    result = run_retention(inst.settings, batch=batch, connect=connect)
    return result, spies[0]


# --- batches ---


@pytest.mark.parametrize("n", [0, 500, 501, 1500])
def test_batches(admin_engine: Engine, instance: Instance, n: int) -> None:
    seed(admin_engine, instance, n, OLD_DAYS)
    result = run_retention(instance.settings)
    assert result == RetentionResult("ok", n)
    assert old_count(admin_engine, instance) == 0


def test_1500_rows_use_3_batches(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 1500, OLD_DAYS)
    result, spy = run_spied(instance, batch=500)
    assert result == RetentionResult("ok", 1500)
    assert [b for b in spy.batches if b > 0] == [500, 500, 500]
    assert max(spy.batches) <= 500
    assert spy.commits >= 3


def test_501_rows_use_batches_500_and_1(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 501, OLD_DAYS)  # QA-009
    result, spy = run_spied(instance, batch=500)
    assert result == RetentionResult("ok", 501)
    assert spy.batches == [500, 1]


# --- cutoff ---


def test_row_at_the_cutoff_stays(admin_engine: Engine, instance: Instance) -> None:
    cutoff = scalar(admin_engine, f"SELECT now() - make_interval(days => {RETENTION_DAYS})")
    with admin_engine.connect() as conn:
        conn.execute(
            text(
                f"INSERT INTO {instance.schema}.conversation (started_at, ended_at) VALUES "
                "(:t, NULL), (:t - interval '1 second', NULL), (:t + interval '1 second', NULL)"
            ),
            {"t": cutoff},
        )
    result, _ = run_spied(instance, fixed=cutoff)
    assert result == RetentionResult("ok", 1)
    left = scalar(
        admin_engine,
        f"SELECT count(*) FROM {instance.schema}.conversation WHERE {AGE} = :t",
        t=cutoff,
    )
    assert left == 1
    assert total_count(admin_engine, instance) == 2


def test_ended_at_set_and_null(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 1, OLD_DAYS, ended=True)
    seed(admin_engine, instance, 1, OLD_DAYS, ended=False)
    seed(admin_engine, instance, 1, NEW_DAYS, ended=True)
    assert run_retention(instance.settings) == RetentionResult("ok", 2)
    assert total_count(admin_engine, instance) == 1
    assert old_count(admin_engine, instance) == 0


def test_retention_days_change_between_runs(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 1, 60)  # QA-011
    assert run_retention(instance.settings) == RetentionResult("ok", 0)
    with admin_engine.connect() as conn:
        conn.execute(text(f"UPDATE {instance.schema}.settings SET retention_days = 30"))
    assert run_retention(instance.settings) == RetentionResult("ok", 1)
    assert total_count(admin_engine, instance) == 0


def test_old_started_at_with_recent_ended_at_stays(
    admin_engine: Engine, instance: Instance
) -> None:
    with admin_engine.connect() as conn:  # QA-012
        conn.execute(text(f"UPDATE {instance.schema}.settings SET retention_days = 30"))
        conn.execute(
            text(
                f"INSERT INTO {instance.schema}.conversation (started_at, ended_at) VALUES "
                "(now() - interval '100 days', now() - interval '10 days')"
            )
        )
    assert run_retention(instance.settings) == RetentionResult("ok", 0)
    assert total_count(admin_engine, instance) == 1


def test_dry_run_on_empty_database(instance: Instance) -> None:
    assert run_retention(instance.settings, dry_run=True) == RetentionResult("ok", 0)  # QA-027


# --- cascade ---


def test_no_orphan_turns(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 5, OLD_DAYS, turns=3)
    seed(admin_engine, instance, 4, NEW_DAYS, turns=3)
    assert run_retention(instance.settings) == RetentionResult("ok", 5)
    orphans = scalar(
        admin_engine,
        f"SELECT count(*) FROM {instance.schema}.turn t "
        f"WHERE NOT EXISTS (SELECT 1 FROM {instance.schema}.conversation c "
        "WHERE c.id = t.conversation_id)",
    )
    assert orphans == 0
    assert scalar(admin_engine, f"SELECT count(*) FROM {instance.schema}.turn") == 12


def test_all_turns_of_one_conversation_are_deleted(
    admin_engine: Engine, instance: Instance
) -> None:
    seed(admin_engine, instance, 1, OLD_DAYS, turns=3)  # QA-044
    assert run_retention(instance.settings) == RetentionResult("ok", 1)
    assert scalar(admin_engine, f"SELECT count(*) FROM {instance.schema}.turn") == 0


# --- repeat and parallel ---


def test_second_run_deletes_nothing(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 10, OLD_DAYS)
    assert run_retention(instance.settings) == RetentionResult("ok", 10)
    assert run_retention(instance.settings) == RetentionResult("ok", 0)


def test_two_parallel_runs(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 1500, OLD_DAYS)
    results: list[RetentionResult] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def run() -> None:
        try:
            barrier.wait()
            results.append(run_retention(instance.settings))
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert errors == []
    assert len(results) == 2
    assert {r.status for r in results} <= {"ok", "busy"}
    assert sum(r.deleted for r in results) == 1500  # each row is deleted once
    assert old_count(admin_engine, instance) == 0


def test_busy_lock_returns_at_once(
    admin_engine: Engine, instance: Instance, admin_url: str
) -> None:
    seed(admin_engine, instance, 5, OLD_DAYS)  # QA-022
    name = schema_name(instance.settings.device_id) + LOCK_SUFFIX
    holder_engine = create_engine(admin_url, poolclass=NullPool)
    try:
        with holder_engine.connect() as holder:
            got = holder.execute(text(LOCK_SQL), {"app": LOCK_APP_KEY, "name": name}).scalar()
            assert got is True
            started = time.perf_counter()
            result = run_retention(instance.settings)
            elapsed = time.perf_counter() - started
            holder.rollback()
    finally:
        holder_engine.dispose()
    assert result == RetentionResult("busy", 0)
    assert elapsed < 5
    assert total_count(admin_engine, instance) == 5


def test_locked_row_is_skipped(admin_engine: Engine, instance: Instance, admin_url: str) -> None:
    seed(admin_engine, instance, 20, OLD_DAYS)
    holder_engine = create_engine(admin_url, poolclass=NullPool)
    try:
        with holder_engine.connect() as holder:
            locked_id = holder.execute(
                text(f"SELECT id FROM {instance.schema}.conversation LIMIT 1 FOR UPDATE")
            ).scalar()
            result = run_retention(instance.settings)
            assert result == RetentionResult("ok", 19)
            holder.rollback()
    finally:
        holder_engine.dispose()
    left = scalar(
        admin_engine, f"SELECT id FROM {instance.schema}.conversation WHERE id = :i", i=locked_id
    )
    assert left == locked_id
    assert total_count(admin_engine, instance) == 1


# --- plan ---


def test_batch_subquery_has_no_sort(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 3000, OLD_DAYS)
    seed(admin_engine, instance, 17000, NEW_DAYS)
    with admin_engine.connect() as conn:
        conn.execute(text(f"ANALYZE {instance.schema}.conversation"))
    subquery = DELETE_SQL.split("IN (", 1)[1].rstrip(")").replace(":batch", "500")
    subquery = subquery.replace(":cutoff", f"now() - make_interval(days => {RETENTION_DAYS})")
    assert OLD in subquery or AGE in subquery
    engine = create_engine(instance.app_url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            # The index must serve the order. Rule out the other plans so a small table
            # cannot hide a missing or mismatched index behind a seq scan with a Sort.
            conn.execute(text("SET enable_seqscan = off"))
            conn.execute(text("SET enable_bitmapscan = off"))
            plan = "\n".join(str(r[0]) for r in conn.execute(text("EXPLAIN " + subquery)))
    finally:
        engine.dispose()
    assert "Sort" not in plan, plan


# --- budget ---


@pytest.mark.slow
def test_budget_under_statement_timeout(
    admin_engine: Engine, instance: Instance, record_property: Callable[[str, object], None]
) -> None:
    engine = create_engine(instance.app_url, poolclass=NullPool)
    try:
        assert scalar(engine, "SHOW statement_timeout") == "10s"
    finally:
        engine.dispose()
    seed(admin_engine, instance, 500, OLD_DAYS, turns=200)
    started = time.perf_counter()
    result = run_retention(instance.settings)
    elapsed = time.perf_counter() - started
    record_property("retention_500x200_seconds", f"{elapsed:.2f}")
    print(f"retention 500 conversations x 200 turns: {elapsed:.2f} s")  # QA results
    assert result == RetentionResult("ok", 500)  # "failed" would carry a QueryCanceled
    assert old_count(admin_engine, instance) == 0
