"""The limit of audit rows for failed logins: rows, summaries and the loop. No database."""

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from web_auth_support import (
    WRONG,
    Clock,
    RecordingAudit,
    configure,
    login,
    make_app,
    make_client,
)

from ota_server.web.audit_limit import (
    MAX_IPS,
    ROWS_PER_WINDOW,
    WINDOW_S,
    FailureAuditLimiter,
    summary_loop,
)
from ota_server.web.auth_deps import write_failure_summaries
from ota_server.web.auth_state import AuthState
from ota_server.web.page_auth import note_failure


def admit_many(limiter: FailureAuditLimiter, n: int, event: str = "login_failed") -> int:
    return sum(limiter.admit(event, "10.0.0.1") for _ in range(n))


def test_rows_stop_at_the_limit_and_the_rest_is_counted() -> None:
    clock = Clock()
    limiter = FailureAuditLimiter(clock)
    assert admit_many(limiter, ROWS_PER_WINDOW + 7) == ROWS_PER_WINDOW
    assert limiter.take() == []  # the window is still open
    clock.now += WINDOW_S
    (summary,) = limiter.take()
    assert (summary.event, summary.ip) == ("login_failed", "10.0.0.1")
    assert summary.detail["reason"] == "rate_limited"
    assert (summary.detail["count"], summary.detail["ips"]) == (7, 1)
    assert str(summary.detail["since"]) <= str(summary.detail["until"])
    assert limiter.take(everything=True) == []  # returned once


def test_a_new_window_has_a_fresh_budget_and_keeps_the_old_count() -> None:
    clock = Clock()
    limiter = FailureAuditLimiter(clock)
    admit_many(limiter, ROWS_PER_WINDOW + 3)
    clock.now += WINDOW_S
    assert admit_many(limiter, ROWS_PER_WINDOW + 4) == ROWS_PER_WINDOW
    assert [s.detail["count"] for s in limiter.take(everything=True)] == [3, 4]


def test_no_summary_without_suppressed_attempts() -> None:
    limiter = FailureAuditLimiter(Clock())
    admit_many(limiter, ROWS_PER_WINDOW)
    assert limiter.take(everything=True) == []


def test_each_event_has_its_own_budget() -> None:
    limiter = FailureAuditLimiter(Clock())
    admit_many(limiter, ROWS_PER_WINDOW + 1)
    assert limiter.admit("reauth_failed", "10.0.0.1")


def test_many_addresses_use_bounded_memory() -> None:
    limiter = FailureAuditLimiter(Clock())
    admit_many(limiter, ROWS_PER_WINDOW)
    for n in range(MAX_IPS + 50):
        limiter.admit("login_failed", f"ip{n}")
    (summary,) = limiter.take(everything=True)
    assert summary.ip is None
    assert (summary.detail["count"], summary.detail["ips"]) == (MAX_IPS + 50, MAX_IPS)


def test_loop_survives_an_error_and_writes_all_on_stop() -> None:
    calls: list[bool] = []

    async def scenario() -> None:
        stop = asyncio.Event()

        async def write(everything: bool) -> None:
            calls.append(everything)
            if len(calls) == 1:
                raise RuntimeError("boom")
            stop.set()  # during a regular run: the last run must still follow

        await asyncio.wait_for(summary_loop(write, stop, interval=0.001), 5)

    asyncio.run(scenario())
    assert calls == [False, False, True]


@pytest.fixture
def flooded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[FastAPI, AuthState, RecordingAudit, Clock]:
    """An app without the global lock, so that only the audit limit bounds the rows."""
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv("OTA_WEB_LOGIN_GLOBAL_LIMIT", "0")
    clock = Clock()
    app, auth, audit = make_app(clock)
    return app, auth, audit, clock


def total(audit: RecordingAudit, event: str) -> int:
    return sum(int(detail.get("count", 1)) for name, _ip, detail in audit.rows if name == event)


def test_a_flood_from_many_addresses_gives_few_rows_and_the_full_count(
    flooded: tuple[FastAPI, AuthState, RecordingAudit, Clock],
) -> None:
    _app, auth, audit, clock = flooded

    async def flood() -> None:
        for n in range(500):  # five failures each lock 100 addresses
            await note_failure(auth, f"10.0.0.{n // 5}", "login_failed")
        clock.now += WINDOW_S
        await write_failure_summaries(auth)

    asyncio.run(flood())
    assert audit.events().count("login_failed") == ROWS_PER_WINDOW + 1
    assert audit.events().count("lockout") == ROWS_PER_WINDOW + 1
    assert total(audit, "login_failed") == 500
    assert total(audit, "lockout") == 100


def test_global_lockout_is_always_written(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv("OTA_WEB_LOGIN_GLOBAL_LIMIT", "200")
    _app, auth, audit = make_app(Clock())

    async def flood() -> None:
        for n in range(200):
            await note_failure(auth, f"10.0.0.{n // 5}", "login_failed")

    asyncio.run(flood())
    assert audit.rows[-1][0] == "lockout" and audit.rows[-1][2]["reason"] == "global_lock"


def test_shutdown_writes_the_open_summary(
    flooded: tuple[FastAPI, AuthState, RecordingAudit, Clock], caplog: pytest.LogCaptureFixture
) -> None:
    """Over HTTP, through the real lifespan."""
    caplog.set_level("INFO")
    app, auth, audit, _clock = flooded
    admit_many(auth.failure_audits, ROWS_PER_WINDOW)  # the budget is spent
    with TestClient(app):
        assert login(make_client(app), WRONG).status_code == 401
        assert audit.rows == []
        assert "audit event=login_failed ip=127.0.0.1 (rate limited)" in caplog.text
    ((event, ip, detail),) = audit.rows
    assert (event, ip, detail["count"]) == ("login_failed", "127.0.0.1", 1)
