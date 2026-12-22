"""QA cases of issue #95 that the other retention modules do not cover.

Skipped without OTA_TEST_DATABASE_URL.
"""

from typing import Any, cast

from sqlalchemy import Connection, Engine, text

from ota_server.db.engine import connect as real_connect
from ota_server.db.retention import DELETE_SQL, RetentionResult, run_retention
from ota_server.db.settings import DbSettings

from .test_retention_pg import (
    NEW_DAYS,
    OLD_DAYS,
    Instance,
    Spy,
    instance,
    run_spied,
    seed,
    total_count,
)

__all__ = ["instance"]  # the imported fixture


class FailSecondDelete(Spy):
    """The second delete batch raises a real database error."""

    deletes = 0

    def execute(self, statement: Any, params: Any = None) -> Any:
        if getattr(statement, "text", "") == DELETE_SQL:
            self.deletes += 1
            if self.deletes == 2:
                return self._conn.execute(text("SELECT 1/0"))
        return super().execute(statement, params)


class SecondRunBeforeCommit(Spy):
    """Starts a second run while the first batch of this run is still uncommitted."""

    def __init__(self, conn: Connection, settings: DbSettings) -> None:
        super().__init__(conn)
        self._settings = settings
        self.second: list[RetentionResult] = []

    def commit(self) -> None:
        if not self.second:
            self.second.append(run_retention(self._settings, batch=10))
        super().commit()


def test_qa_002_each_transaction_holds_at_most_500_rows(
    admin_engine: Engine, instance: Instance
) -> None:
    seed(admin_engine, instance, 1201, OLD_DAYS)
    result, spy = run_spied(instance, batch=500)
    assert result == RetentionResult("ok", 1201)
    assert spy.batches == [500, 500, 201]
    assert spy.commits == 3


def test_qa_003_qa_004_failed_run_keeps_batches_and_next_run_finishes(
    admin_engine: Engine, instance: Instance
) -> None:
    seed(admin_engine, instance, 30, OLD_DAYS)

    def connect(settings: DbSettings) -> Connection:
        return cast(Connection, FailSecondDelete(real_connect(settings)))

    failed = run_retention(instance.settings, batch=10, connect=connect)
    assert failed == RetentionResult("failed", 10)  # QA-003
    assert total_count(admin_engine, instance) == 20
    assert run_retention(instance.settings, batch=10) == RetentionResult("ok", 20)  # QA-004
    assert total_count(admin_engine, instance) == 0


def test_qa_005_busy_run_leaves_the_backlog(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 30, OLD_DAYS)
    spies: list[SecondRunBeforeCommit] = []

    def connect(settings: DbSettings) -> Connection:
        spies.append(SecondRunBeforeCommit(real_connect(settings), instance.settings))
        return cast(Connection, spies[0])

    first = run_retention(instance.settings, batch=10, connect=connect)
    assert spies[0].second == [RetentionResult("busy", 0)]
    assert first == RetentionResult("ok", 30)  # so the second run took none of the rows
    assert total_count(admin_engine, instance) == 0


def test_qa_006_repeated_run_on_an_empty_backlog(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 3, NEW_DAYS)
    for _ in range(2):
        assert run_retention(instance.settings) == RetentionResult("ok", 0)
    assert total_count(admin_engine, instance) == 3
