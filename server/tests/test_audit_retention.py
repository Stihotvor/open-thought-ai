"""run_audit_retention(): batching, cap, lock, dry run, SQLSTATE hints (fake connection)."""

import logging
from typing import Any

from sqlalchemy.exc import ProgrammingError

from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.retention import RetentionResult
from ota_server.db.settings import DbSettings

URL = "postgresql+psycopg://user:s3cretpw@db.example:5432/ota"


class Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar(self) -> object:
        return self._value


class Orig(Exception):
    def __init__(self, sqlstate: str | None) -> None:
        super().__init__("driver text SELECT s3cretpw")
        self.sqlstate = sqlstate


def db_error(sqlstate: str | None) -> ProgrammingError:
    return ProgrammingError("x", {}, Orig(sqlstate))


class AuditFakeConnection:
    def __init__(
        self,
        returns: list[int] | None = None,
        always: int | None = None,
        days: int | None = 365,
        error: Exception | None = None,
        dry: int = 0,
    ) -> None:
        self.returns = list(returns or [])
        self.always = always
        self.days = days
        self.error = error
        self.dry = dry
        self.statements: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Result:
        sql = str(statement)
        self.statements.append(sql)
        self.params.append(params or {})
        if "audit_retention_days" in sql:
            return Result(self.days)
        if "pg_try_advisory_xact_lock" in sql:
            return Result(True)
        if "purge_admin_audit(:batch, true)" in sql:
            return Result(self.dry)
        if self.error is not None:
            raise self.error
        return Result(self.always if self.always is not None else self.returns.pop(0))

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True

    def count(self, fragment: str) -> int:
        return sum(fragment in s for s in self.statements)


def settings() -> DbSettings:
    return DbSettings(device_id="dev", database_url=URL)  # type: ignore[arg-type]


def run(fake: AuditFakeConnection, **kwargs: Any) -> RetentionResult:
    return run_audit_retention(settings(), connect=lambda _s: fake, **kwargs)  # type: ignore[arg-type,return-value]


def test_batches_end_on_a_short_batch() -> None:
    fake = AuditFakeConnection(returns=[500, 120])
    assert run(fake) == RetentionResult("ok", 620)
    assert fake.commits == 2
    assert fake.closed


def test_200_batch_cap_is_ok_and_logs_capped(caplog: Any) -> None:
    fake = AuditFakeConnection(always=500)
    with caplog.at_level(logging.INFO):
        result = run(fake)
    assert result == RetentionResult("ok", 100000)
    assert fake.count("purge_admin_audit(:batch, false)") == 200
    assert any("capped" in r.getMessage() for r in caplog.records)


def test_lock_suffix_is_audit_retention() -> None:
    fake = AuditFakeConnection(returns=[1])
    run(fake)
    locks = [p for s, p in zip(fake.statements, fake.params, strict=True) if "advisory" in s]
    assert locks == [{"app": LOCK_APP_KEY, "name": "ota_dev:audit-retention"}]


def test_missing_settings_row_is_skipped(caplog: Any) -> None:
    fake = AuditFakeConnection(days=None)
    with caplog.at_level(logging.WARNING):
        result = run(fake)
    assert result == RetentionResult("skipped", 0)
    assert fake.count("purge_admin_audit") == 0
    assert "retention phase=audit skipped: no settings row" in caplog.text


def test_dry_run_is_one_select_no_lock() -> None:
    fake = AuditFakeConnection(dry=7)
    assert run(fake, dry_run=True) == RetentionResult("ok", 7)
    assert fake.count("purge_admin_audit(:batch, true)") == 1
    assert fake.count("purge_admin_audit(:batch, false)") == 0
    assert fake.count("advisory") == 0


def failing(sqlstate: str | None, caplog: Any) -> tuple[RetentionResult, str]:
    fake = AuditFakeConnection(error=db_error(sqlstate))
    with caplog.at_level(logging.INFO):
        result = run(fake)
    return result, " ".join(r.getMessage() for r in caplog.records)


def test_sqlstate_42883_logs_function_missing(caplog: Any) -> None:
    result, text = failing("42883", caplog)
    assert result.status == "failed"
    assert "retention phase=audit failed (ProgrammingError): function missing" in text
    assert "SELECT" not in text and "s3cretpw" not in text


def test_sqlstate_42501_logs_no_execute_right(caplog: Any) -> None:
    result, text = failing("42501", caplog)
    assert result.status == "failed"
    assert "retention phase=audit failed (ProgrammingError): no execute right" in text


def test_other_error_logs_class_name_only(caplog: Any) -> None:
    _result, text = failing("23505", caplog)
    assert "retention phase=audit failed (ProgrammingError)" in text
    assert "function missing" not in text and "no execute right" not in text
    assert "s3cretpw" not in text and "SELECT" not in text


def test_batch_is_clamped_to_1_500() -> None:
    low = AuditFakeConnection(returns=[0])
    run(low, batch=0)
    assert low.params[-1]["batch"] == 1
    high = AuditFakeConnection(returns=[0])
    run(high, batch=900)
    assert high.params[-1]["batch"] == 500


def test_finish_line_has_phase_audit(caplog: Any) -> None:
    with caplog.at_level(logging.INFO):
        run(AuditFakeConnection(returns=[3]))
    assert "retention finished: phase=audit status=ok deleted=3" in caplog.text
