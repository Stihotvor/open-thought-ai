"""run_retention(): batching, lock, timeout halving, failure paths (fake connection)."""

import logging
from typing import Any

from psycopg.errors import QueryCanceled
from sqlalchemy.exc import OperationalError, ProgrammingError

from ota_server.db.batch_loop import delete_batches
from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.retention import (
    AGE,
    COUNT_SQL,
    DELETE_SQL,
    LOCK_SUFFIX,
    RetentionResult,
    run_retention,
)
from ota_server.db.settings import DbSettings

URL = "postgresql+psycopg://user:s3cretpw@db.example:5432/ota"
CUTOFF = "cutoff-marker"


class FakeResult:
    def __init__(self, value: object = None, rowcount: int = 0) -> None:
        self._value = value
        self.rowcount = rowcount

    def scalar(self) -> object:
        return self._value


class FakeConnection:
    def __init__(
        self,
        old: int = 0,
        days: int | None = 30,
        lock_free: bool = True,
        cancel_above: int | None = None,
        error: Exception | None = None,
        count: int = 0,
    ) -> None:
        self.old = old
        self.days = days
        self.lock_free = lock_free
        self.cancel_above = cancel_above  # DELETE raises QueryCanceled above this size
        self.error = error
        self.count = count
        self.log: list[str] = []  # statement labels and "commit" / "rollback" / "close"
        self.statements: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.deletes: list[int] = []  # batch size of every DELETE attempt

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        sql, args = str(statement), params or {}
        self.statements.append(sql)
        self.params.append(args)
        if "retention_days" in sql:
            self.log.append("settings")
            return FakeResult(self.days)
        if "make_interval" in sql:
            self.log.append("cutoff")
            return FakeResult(CUTOFF)
        if "pg_try_advisory_xact_lock" in sql:
            self.log.append("lock")
            return FakeResult(self.lock_free)
        if "count(*)" in sql:
            self.log.append("count")
            return FakeResult(self.count)
        return self._delete(args)

    def _delete(self, args: dict[str, Any]) -> FakeResult:
        self.log.append("delete")
        batch = args["batch"]
        self.deletes.append(batch)
        if self.error is not None:
            raise self.error
        if self.cancel_above is not None and batch > self.cancel_above:
            raise OperationalError("DELETE", {}, QueryCanceled("canceling statement"))
        done = min(batch, self.old)
        self.old -= done
        return FakeResult(rowcount=done)

    def commit(self) -> None:
        self.log.append("commit")

    def rollback(self) -> None:
        self.log.append("rollback")

    def close(self) -> None:
        self.log.append("close")

    def delete_sql(self) -> str:
        return next(s for s in self.statements if s.lstrip().upper().startswith("DELETE"))


def settings() -> DbSettings:
    return DbSettings(device_id="dev", database_url=URL)  # type: ignore[arg-type]


def run(fake: FakeConnection, **kwargs: Any) -> RetentionResult:
    return run_retention(settings(), connect=lambda _s: fake, **kwargs)  # type: ignore[arg-type,return-value]


def test_old_conversations_are_deleted_in_batches() -> None:
    fake = FakeConnection(old=1200)
    result = run(fake, batch=500)
    assert fake.deletes == [500, 500, 500]
    assert fake.log.count("commit") == 3
    assert result == RetentionResult(status="ok", deleted=1200)
    assert fake.log[-1] == "close"


def test_exact_multiple_ends_with_an_empty_batch() -> None:
    fake = FakeConnection(old=500)
    assert run(fake, batch=500) == RetentionResult("ok", 500)
    assert fake.deletes == [500, 500]


def test_missing_settings_row(caplog: Any) -> None:
    fake = FakeConnection(days=None)
    with caplog.at_level(logging.WARNING):
        result = run(fake)
    assert "delete" not in fake.log
    assert result == RetentionResult(status="skipped", deleted=0)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert fake.log[-1] == "close"


def test_lock_is_busy() -> None:
    fake = FakeConnection(old=10, lock_free=False)
    result = run(fake)
    assert "delete" not in fake.log
    assert result.status == "busy"
    assert result.deleted == 0


def test_busy_after_a_batch_keeps_the_count() -> None:
    fake = FakeConnection(old=1000)
    original = fake.execute
    locks = 0

    def execute(statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        nonlocal locks
        if "pg_try_advisory_xact_lock" in str(statement):
            locks += 1
            if locks == 2:
                fake.lock_free = False
        return original(statement, params)

    fake.execute = execute  # type: ignore[method-assign]
    assert run(fake, batch=500) == RetentionResult("busy", 500)


def test_lock_is_the_first_statement_of_each_batch() -> None:
    fake = FakeConnection(old=600)
    run(fake, batch=500)
    assert fake.log == [
        "settings", "cutoff", "rollback",
        "lock", "delete", "commit",
        "lock", "delete", "commit",
        "close",
    ]  # fmt: skip
    locks = [
        (s, p) for s, p in zip(fake.statements, fake.params, strict=True) if "pg_try_advisory" in s
    ]
    assert len(locks) == 2
    for sql, args in locks:
        assert "hashtext" in sql
        assert args == {"app": LOCK_APP_KEY, "name": "ota_dev:retention"}


def test_statement_timeout_halves_the_batch() -> None:
    fake = FakeConnection(old=100, cancel_above=125)
    result = run(fake, batch=500)
    assert fake.deletes == [500, 250, 125]
    assert fake.log.count("rollback") == 3  # one after the reads, two after failures
    assert fake.log.count("commit") == 1
    assert result == RetentionResult("ok", 100)


def test_floor_also_fails() -> None:
    fake = FakeConnection(old=500, cancel_above=0)
    result = run(fake, batch=500)
    assert fake.deletes == [500, 250, 125, 62, 31, 15, 10]
    assert min(fake.deletes) == 10
    assert result == RetentionResult(status="failed", deleted=0)


def test_floor_fails_and_keeps_committed_batches() -> None:
    fake = FakeConnection(old=2000)
    state = {"n": 0}
    original = fake._delete

    def delete(args: dict[str, Any]) -> FakeResult:
        state["n"] += 1
        if state["n"] == 1:
            return original(args)
        fake.deletes.append(args["batch"])
        raise OperationalError("DELETE", {}, QueryCanceled("canceling statement"))

    fake._delete = delete  # type: ignore[method-assign]
    result = run(fake, batch=500)
    assert fake.deletes == [500, 500, 250, 125, 62, 31, 15, 10]
    assert result == RetentionResult(status="failed", deleted=500)
    assert fake.log[-2:] == ["rollback", "close"]


def test_other_error_logs_the_class_name_only(caplog: Any) -> None:
    secret = "s3cretpw db.example SELECT"
    fake = FakeConnection(old=10, error=ProgrammingError(secret, {}, Exception(secret)))
    with caplog.at_level(logging.INFO):
        result = run(fake)
    assert result.status == "failed"
    assert "rollback" in fake.log
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "ProgrammingError" in text
    assert "s3cretpw" not in text and "db.example" not in text and "SELECT" not in text


def test_non_timeout_operational_error_is_failed() -> None:
    fake = FakeConnection(old=10, error=OperationalError("x", {}, Exception("boom")))
    assert run(fake).status == "failed"
    assert fake.deletes == [500]


def test_strict_cutoff_and_age_expression() -> None:
    fake = FakeConnection(old=1)
    run(fake)
    sql = " ".join(fake.delete_sql().split())
    age = "coalesce(ended_at, started_at)"
    assert f"{age} < :cutoff" in sql
    assert "<=" not in sql
    assert f"ORDER BY {age}" in sql
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "ota_" not in sql and "." not in sql.replace("coalesce(ended_at, started_at)", "")
    cutoff_sql = next(s for s in fake.statements if "make_interval" in s)
    assert "make_interval(days => CAST(:d AS integer))" in cutoff_sql
    delete_params = fake.params[fake.statements.index(fake.delete_sql())]
    assert delete_params["cutoff"] == CUTOFF


def test_dry_run() -> None:
    fake = FakeConnection(old=99, count=7)
    result = run(fake, dry_run=True)
    assert "delete" not in fake.log
    assert "lock" not in fake.log
    assert result == RetentionResult(status="ok", deleted=7)
    count_sql = next(s for s in fake.statements if "count(*)" in s)
    assert "coalesce(ended_at, started_at) < :cutoff" in " ".join(count_sql.split())


def test_connect_failure_is_failed(caplog: Any) -> None:
    def boom(_settings: DbSettings) -> Any:
        raise OperationalError("x", {}, Exception(URL))

    with caplog.at_level(logging.INFO):
        result = run_retention(settings(), connect=boom)
    assert result == RetentionResult(status="failed", deleted=0)
    assert "s3cretpw" not in " ".join(r.getMessage() for r in caplog.records)


def test_one_summary_line_per_run(caplog: Any) -> None:
    with caplog.at_level(logging.INFO):
        run(FakeConnection(old=3))
    lines = [r.getMessage() for r in caplog.records if "retention" in r.getMessage()]
    assert len(lines) == 1
    assert "ok" in lines[0] and "3" in lines[0]


def test_batch_is_clamped_to_1_500() -> None:
    low = FakeConnection(old=2)
    run(low, batch=0)
    assert low.deletes[0] == 1
    high = FakeConnection(old=1)
    run(high, batch=900)
    assert high.deletes == [500]


def test_max_batches_caps_the_loop() -> None:
    fake = FakeConnection(old=5000)
    result = delete_batches(
        fake,  # type: ignore[arg-type]
        "ota_dev",
        sql=DELETE_SQL,
        params={"cutoff": CUTOFF},
        read_count=lambda r: r.rowcount,
        suffix=LOCK_SUFFIX,
        label="retention",
        batch=500,
        max_batches=2,
    )
    assert result == RetentionResult("ok", 1000)


def test_age_expression_is_in_both_statements() -> None:
    assert AGE == "coalesce(ended_at, started_at)"
    assert AGE in DELETE_SQL
    assert AGE in COUNT_SQL
