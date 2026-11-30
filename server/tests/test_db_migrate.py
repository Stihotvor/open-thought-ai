"""migrate(): call order, lock polling, failure paths. A fake connection records the calls."""

import logging
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import Connection
from sqlalchemy.exc import OperationalError

from ota_server.db.backup import BackupError
from ota_server.db.lock import LOCK_APP_KEY
from ota_server.db.migrate import MigrationError, migrate
from ota_server.db.settings import DbSettings

URL = "postgresql+psycopg://user:s3cretpw@db.example:5432/ota"


class FakeResult:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar(self) -> object:
        return self._value


class FakeConnection:
    def __init__(self, busy_polls: int | None = 0, schema_exists: bool = False) -> None:
        self.calls: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.busy_polls = busy_polls  # None: always busy
        self.schema_exists = schema_exists
        self.polls = 0

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.params.append(params or {})
        if "pg_try_advisory_lock" in sql:
            self.polls += 1
            free = self.busy_polls is not None and self.polls > self.busy_polls
            self.calls.append("pg_try_advisory_lock")
            return FakeResult(free)
        if "to_regnamespace" in sql:
            self.calls.append("to_regnamespace")
            return FakeResult("ota_dev" if self.schema_exists else None)
        self.calls.append(self._label(sql))
        return FakeResult(None)

    @staticmethod
    def _label(sql: str) -> str:
        for key in (
            "CREATE SCHEMA",
            "lock_timeout",
            "search_path",
            "statement_timeout",
            "idle_in",
            "pg_advisory_unlock",
        ):
            if key in sql:
                return key
        return sql

    def commit(self) -> None:
        self.calls.append("COMMIT")

    def rollback(self) -> None:
        self.calls.append("rollback")

    def close(self) -> None:
        self.calls.append("close")


@pytest.fixture
def settings() -> DbSettings:
    return DbSettings(device_id="dev", database_url=URL)  # type: ignore[arg-type]


class Harness:
    def __init__(self, conn: FakeConnection, fail: bool = False) -> None:
        self.conn = conn
        self.fail = fail
        self.revisions: list[str] = []

    def connect(self, _settings: DbSettings) -> Connection:
        return self.conn  # type: ignore[return-value]

    def upgrade(self, config: Config, revision: str) -> None:
        self.conn.calls.append("upgrade")
        assert config.attributes["connection"] is self.conn
        assert config.get_main_option("version_table_schema") == "ota_dev"
        assert revision == "head"
        if self.fail:
            raise RuntimeError("boom")

    def downgrade(self, _config: Config, revision: str) -> None:
        self.conn.calls.append("downgrade")
        self.revisions.append(revision)

    def run(self, settings: DbSettings, **kw: Any) -> None:
        migrate(
            settings,
            connect=self.connect,
            upgrade_fn=self.upgrade,
            downgrade_fn=self.downgrade,
            lock_wait_seconds=kw.pop("lock_wait_seconds", 1.0),
            poll_seconds=0.0,
            **kw,
        )


def test_call_order_on_fresh_database(settings: DbSettings) -> None:
    conn = FakeConnection()
    Harness(conn).run(settings)
    assert conn.calls == [
        "pg_try_advisory_lock",
        "COMMIT",
        "statement_timeout",
        "idle_in",
        "to_regnamespace",
        "CREATE SCHEMA",
        "COMMIT",
        "lock_timeout",
        "search_path",
        "COMMIT",
        "upgrade",
        "rollback",
        "pg_advisory_unlock",
        "close",
    ]


def test_existing_schema_is_not_created_again(settings: DbSettings) -> None:
    conn = FakeConnection(schema_exists=True)
    Harness(conn).run(settings)
    assert "CREATE SCHEMA" not in conn.calls


def test_lock_is_polled_with_bound_schema(settings: DbSettings) -> None:
    conn = FakeConnection(busy_polls=2)
    Harness(conn).run(settings)
    assert conn.calls.count("pg_try_advisory_lock") == 3
    polls = [p for p in conn.params if "app" in p and p.get("app") == LOCK_APP_KEY]
    assert all(p["schema"] == "ota_dev" for p in polls)
    assert len(polls) == 4  # three polls and the unlock


def test_lock_wait_exceeds_bound(settings: DbSettings, caplog: pytest.LogCaptureFixture) -> None:
    conn = FakeConnection(busy_polls=None)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(MigrationError):
        Harness(conn).run(settings, lock_wait_seconds=0.05)
    assert "upgrade" not in conn.calls
    assert "pg_advisory_unlock" not in conn.calls
    assert "close" in conn.calls
    assert all(
        "s3cretpw" not in r.getMessage() and "db.example" not in r.getMessage()
        for r in caplog.records
    )


def test_unreachable_database(settings: DbSettings, caplog: pytest.LogCaptureFixture) -> None:
    def connect(_settings: DbSettings) -> Connection:
        raise OperationalError("connect", {}, Exception(f"could not connect to {URL}"))

    caplog.set_level(logging.DEBUG)
    with pytest.raises(MigrationError) as info:
        migrate(settings, connect=connect)
    assert "s3cretpw" not in str(info.value)
    assert "s3cretpw" not in caplog.text
    assert info.value.__cause__ is None


def test_upgrade_fails_still_releases(settings: DbSettings) -> None:
    conn = FakeConnection()
    with pytest.raises(RuntimeError, match="boom"):
        Harness(conn, fail=True).run(settings)
    assert conn.calls[-3:] == ["rollback", "pg_advisory_unlock", "close"]


def test_release_failure_keeps_original_error_and_closes(
    settings: DbSettings, caplog: pytest.LogCaptureFixture
) -> None:
    class BadRelease(FakeConnection):
        def rollback(self) -> None:
            super().rollback()
            raise OSError(URL)

    conn = BadRelease()
    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match="boom"):
        Harness(conn, fail=True).run(settings)
    assert conn.calls[-1] == "close"
    assert "OSError" in caplog.text
    assert "s3cretpw" not in caplog.text


def test_downgrade_needs_explicit_flag(settings: DbSettings) -> None:
    conn = FakeConnection()
    with pytest.raises(MigrationError):
        Harness(conn).run(settings, downgrade=True)
    assert "downgrade" not in conn.calls
    assert conn.calls == []


def test_downgrade_runs_with_flag(settings: DbSettings) -> None:
    conn = FakeConnection()
    Harness(conn).run(settings, downgrade=True, allow_downgrade=True)
    assert "downgrade" in conn.calls


def test_downgrade_default_target_is_one_step(settings: DbSettings) -> None:
    harness = Harness(FakeConnection())
    harness.run(settings, downgrade=True, allow_downgrade=True)
    assert harness.revisions == ["-1"]


def test_downgrade_target_can_be_set(settings: DbSettings) -> None:
    harness = Harness(FakeConnection())
    harness.run(settings, downgrade=True, allow_downgrade=True, downgrade_target="base")
    assert harness.revisions == ["base"]


def test_lock_helpers_live_only_in_lock_module() -> None:
    from pathlib import Path

    import ota_server.db.migrate as migrate_module

    source = Path(migrate_module.__file__).read_text()
    for name in ("def acquire_lock", "def release_lock", "LOCK_APP_KEY ="):
        assert name not in source


class DumpSpy:
    def __init__(self, conn: FakeConnection, fail: bool = False) -> None:
        self.conn = conn
        self.fail = fail
        self.args: list[tuple[str, str, Path]] = []

    def has_tables(self, _connection: Connection, _schema: str) -> bool:
        self.conn.calls.append("has_tables")
        return True

    def dump(self, url: Any, device_id: str, backup_dir: Path) -> None:
        self.conn.calls.append("dump")
        self.args.append((url.get_secret_value(), device_id, backup_dir))
        # the last call before the dump must be a commit: no open transaction
        assert self.conn.calls[-3:] == ["has_tables", "COMMIT", "dump"]
        if self.fail:
            raise BackupError("pg_dump failed")


def _with_backup(tmp_path: Path) -> DbSettings:
    return DbSettings(device_id="dev", database_url=URL, backup_dir=tmp_path)  # type: ignore[arg-type]


def _run_dump(settings: DbSettings, spy: DumpSpy, conn: FakeConnection, **kw: Any) -> None:
    Harness(conn).run(settings, dump_fn=spy.dump, has_tables_fn=spy.has_tables, **kw)


def test_dump_runs_between_ensure_schema_and_run(tmp_path: Path) -> None:
    conn = FakeConnection(schema_exists=True)
    spy = DumpSpy(conn)
    _run_dump(_with_backup(tmp_path), spy, conn)
    calls = conn.calls
    assert calls.index("to_regnamespace") < calls.index("has_tables") < calls.index("dump")
    assert calls.index("dump") < calls.index("upgrade")
    assert calls.count("dump") == 1
    assert spy.args == [(URL, "dev", tmp_path)]


def test_dump_runs_for_downgrade(tmp_path: Path) -> None:
    conn = FakeConnection(schema_exists=True)
    spy = DumpSpy(conn)
    _run_dump(_with_backup(tmp_path), spy, conn, downgrade=True, allow_downgrade=True)
    assert conn.calls.index("dump") < conn.calls.index("downgrade")
    assert conn.calls.count("dump") == 1


def test_no_dump_without_backup_dir(settings: DbSettings) -> None:
    conn = FakeConnection()
    spy = DumpSpy(conn)
    _run_dump(settings, spy, conn)
    assert "dump" not in conn.calls
    assert "has_tables" not in conn.calls


def test_no_dump_when_schema_has_no_tables(tmp_path: Path) -> None:
    conn = FakeConnection()
    spy = DumpSpy(conn)
    spy.has_tables = lambda _c, _s: False  # type: ignore[assignment,method-assign]
    _run_dump(_with_backup(tmp_path), spy, conn)
    assert "dump" not in conn.calls
    assert "upgrade" in conn.calls


def test_failed_dump_stops_the_run_and_releases(tmp_path: Path) -> None:
    conn = FakeConnection(schema_exists=True)
    spy = DumpSpy(conn, fail=True)
    with pytest.raises(MigrationError, match="pre-migration backup failed") as info:
        _run_dump(_with_backup(tmp_path), spy, conn)
    assert "upgrade" not in conn.calls
    assert "pg_advisory_unlock" in conn.calls
    assert "s3cretpw" not in str(info.value)
    assert info.value.__cause__ is None


def test_failed_dump_message_carries_the_fixed_reason(tmp_path: Path) -> None:
    from ota_server.db.backup import MSG_LOCKED

    conn = FakeConnection(schema_exists=True)
    spy = DumpSpy(conn)

    def locked(*_a: Any) -> None:
        raise BackupError(MSG_LOCKED)

    with pytest.raises(MigrationError) as info:
        Harness(conn).run(_with_backup(tmp_path), dump_fn=locked, has_tables_fn=spy.has_tables)
    assert str(info.value) == f"pre-migration backup failed: {MSG_LOCKED}"
