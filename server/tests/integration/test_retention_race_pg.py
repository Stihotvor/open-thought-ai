"""run_retention against a real Postgres 16: a large backlog and the turn insert races.

Uses the fixture and helpers of test_retention_pg.py. Skipped without OTA_TEST_DATABASE_URL.
"""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from psycopg.errors import ForeignKeyViolation
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from ota_server.db.engine import connect as real_connect
from ota_server.db.retention import RetentionResult, run_retention
from ota_server.db.settings import DbSettings

from .test_retention_pg import OLD_DAYS, Instance, Spy, instance, scalar, seed, total_count

__all__ = ["instance"]  # the imported fixture

BLOCK_DEADLINE_SECONDS = 5.0  # well below the 10 s statement timeout of the app role


@contextmanager
def app_connection(inst: Instance) -> Iterator[Connection]:
    """A second app-role connection. It is not autocommit."""
    engine = create_engine(inst.app_url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            yield conn
    finally:
        engine.dispose()


def backend_pid(conn: Connection) -> int:
    return int(conn.execute(text("SELECT pg_backend_pid()")).scalar_one())


def insert_turn(conn: Connection, inst: Instance, conversation_id: Any) -> None:
    conn.execute(
        text(
            f"INSERT INTO {inst.schema}.turn (conversation_id, role, content) "
            "VALUES (:c, 'user', 'x')"
        ),
        {"c": conversation_id},
    )


def turn_count(engine: Engine, inst: Instance) -> int:
    return int(scalar(engine, f"SELECT count(*) FROM {inst.schema}.turn"))


def is_blocked_by(engine: Engine, blocked_pid: int, blocker_pid: int) -> bool:
    """Poll until blocker_pid blocks blocked_pid, or the deadline passes."""
    deadline = time.monotonic() + BLOCK_DEADLINE_SECONDS
    while time.monotonic() < deadline:
        sql = "SELECT CAST(:blocker AS integer) = ANY(pg_blocking_pids(:blocked))"
        if scalar(engine, sql, blocker=blocker_pid, blocked=blocked_pid):
            return True
        time.sleep(0.05)
    return False


class PausingSpy(Spy):
    """Pauses before the commit of a delete batch with rows, to race a turn insert."""

    def __init__(self, conn: Connection, race: "InsertRace") -> None:
        super().__init__(conn)
        self._race = race

    def commit(self) -> None:
        if self.batches and self.batches[-1] > 0 and not self._race.started:
            self._race.start(backend_pid(self._conn))
        super().commit()


class InsertRace:
    """One turn insert in a thread, on its own connection."""

    def __init__(
        self, watcher: Engine, inst: Instance, conn: Connection, conversation_id: Any
    ) -> None:
        self._watcher = watcher
        self._conn = conn
        self._pid = backend_pid(conn)
        self.thread = threading.Thread(target=self._insert, args=(inst, conversation_id))
        self.started = False
        self.blocked = False
        self.errors: list[Exception] = []

    def _insert(self, inst: Instance, conversation_id: Any) -> None:
        try:
            insert_turn(self._conn, inst, conversation_id)
            self._conn.commit()
        except Exception as exc:  # collected and asserted by the test
            self.errors.append(exc)

    def start(self, job_pid: int) -> None:
        self.started = True
        self.thread.start()
        self.blocked = is_blocked_by(self._watcher, self._pid, job_pid)


def test_one_run_deletes_the_whole_backlog(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 2100, OLD_DAYS)  # 210 batches, more than the audit limit of 200
    result = run_retention(instance.settings, batch=10)
    assert result == RetentionResult("ok", 2100)
    assert total_count(admin_engine, instance) == 0


def test_delete_wins_against_a_turn_insert(admin_engine: Engine, instance: Instance) -> None:
    seed(admin_engine, instance, 1, OLD_DAYS)
    conversation_id = scalar(admin_engine, f"SELECT id FROM {instance.schema}.conversation")
    with app_connection(instance) as inserter:
        race = InsertRace(admin_engine, instance, inserter, conversation_id)

        def connect(settings: DbSettings) -> Connection:
            return cast(Connection, PausingSpy(real_connect(settings), race))

        result = run_retention(instance.settings, connect=connect)
        assert race.started
        race.thread.join(timeout=30)
        assert not race.thread.is_alive()
    assert race.blocked
    assert len(race.errors) == 1
    error = race.errors[0]
    assert isinstance(error, IntegrityError)
    assert isinstance(error.orig, ForeignKeyViolation)
    assert error.orig.sqlstate == "23503"
    assert result == RetentionResult("ok", 1)
    assert turn_count(admin_engine, instance) == 0


def test_uncommitted_turn_insert_wins_against_the_delete(
    admin_engine: Engine, instance: Instance
) -> None:
    seed(admin_engine, instance, 2, OLD_DAYS)
    conversation_id = scalar(admin_engine, f"SELECT id FROM {instance.schema}.conversation LIMIT 1")
    with app_connection(instance) as inserter:
        insert_turn(inserter, instance, conversation_id)
        assert run_retention(instance.settings, batch=10) == RetentionResult("ok", 1)
        inserter.commit()
    assert run_retention(instance.settings, batch=10) == RetentionResult("ok", 1)
    assert total_count(admin_engine, instance) == 0
    assert turn_count(admin_engine, instance) == 0
