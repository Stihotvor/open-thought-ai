"""Web pages T3: db_conn (read-only transaction, semaphore, error mapping) with fakes."""

import logging
import threading
import time
from typing import Any, cast

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import Connection
from sqlalchemy.exc import OperationalError

from ota_server.db.settings import DbSettings
from ota_server.web import db as web_db


class QueryCanceled(Exception):  # noqa: N818 - the class name is what the code checks
    pass


class LockNotAvailable(Exception):  # noqa: N818
    pass


class FakeConn:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.closed = False

    def execute(self, statement: Any, params: Any = None) -> None:
        self.statements.append(str(statement))

    def close(self) -> None:
        self.closed = True


def settings() -> DbSettings:
    return DbSettings(device_id="test")


def make_sem(n: int = 3) -> threading.BoundedSemaphore:
    return threading.BoundedSemaphore(n)


def test_connection_closes_on_error() -> None:
    conn, sem = FakeConn(), make_sem()
    with (
        pytest.raises(ValueError),
        web_db.db_conn(settings(), connect=lambda s: cast(Connection, conn), sem=sem),
    ):
        raise ValueError("boom")
    assert conn.closed
    for _ in range(3):
        assert sem.acquire(blocking=False)


def test_transaction_setup_order() -> None:
    conn = FakeConn()
    with web_db.db_conn(settings(), connect=lambda s: cast(Connection, conn), sem=make_sem()):
        pass
    assert conn.statements[:3] == [
        "SET TRANSACTION READ ONLY",
        "SET LOCAL statement_timeout = '3s'",
        "SET LOCAL lock_timeout = '1s'",
    ]


def test_semaphore_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_db, "ACQUIRE_TIMEOUT_S", 0.05)
    sem = make_sem()
    for _ in range(3):
        sem.acquire()
    opened: list[int] = []
    with (
        pytest.raises(HTTPException) as info,
        web_db.db_conn(settings(), connect=lambda s: cast(Connection, opened.append(1)), sem=sem),
    ):
        pass
    assert info.value.status_code == 503
    assert not opened


@pytest.mark.parametrize("name", ["QueryCanceled", "LockNotAvailable"])
def test_query_cancelled_or_lock_timeout(name: str, caplog: pytest.LogCaptureFixture) -> None:
    orig = {"QueryCanceled": QueryCanceled, "LockNotAvailable": LockNotAvailable}[name](
        "secret SQL text"
    )
    conn, sem = FakeConn(), make_sem()
    caplog.set_level(logging.INFO)
    with (
        pytest.raises(HTTPException) as info,
        web_db.db_conn(settings(), connect=lambda s: cast(Connection, conn), sem=sem),
    ):
        raise OperationalError("SELECT secret", {}, orig)
    assert info.value.status_code == 503
    assert conn.closed
    assert name in caplog.text
    assert "secret" not in caplog.text


def test_busy_slots_fail_fast() -> None:
    """With all 3 slots held, the 4th request gets 503 at once (measured, limit 50 ms)."""
    sem = make_sem()
    for _ in range(3):
        sem.acquire()
    started = time.perf_counter()
    with (
        pytest.raises(HTTPException) as info,
        web_db.db_conn(settings(), connect=lambda s: cast(Connection, FakeConn()), sem=sem),
    ):
        pass
    elapsed_ms = (time.perf_counter() - started) * 1000
    print(f"busy slots: 503 after {elapsed_ms:.2f} ms")
    assert info.value.status_code == 503
    assert elapsed_ms < 50


def test_one_engine_for_many_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[tuple[str, int]] = []

    class FakeEngine:
        def connect(self) -> FakeConn:
            return FakeConn()

    def build(url: str, timeout: int) -> FakeEngine:
        built.append((url, timeout))
        return FakeEngine()

    monkeypatch.setattr(web_db, "build_engine", build)
    web_db._engine.cache_clear()
    cfg = DbSettings(device_id="test", database_url=SecretStr("postgresql+psycopg://u:p@h/d"))
    for _ in range(20):
        web_db._connect(cfg)
    assert built == [("postgresql+psycopg://u:p@h/d", web_db.WEB_CONNECT_TIMEOUT_S)]
    web_db._engine.cache_clear()


def test_connect_without_url_is_a_value_error() -> None:
    with pytest.raises(ValueError):
        web_db._connect(settings())
