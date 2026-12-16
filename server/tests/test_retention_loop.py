"""Retention loop: fake sleep and a patched run_retention. No database."""

import asyncio
import hashlib
import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ota_server import main as main_module
from ota_server import retention_loop as loop_module
from ota_server.config import get_settings
from ota_server.db.retention import RetentionResult
from ota_server.db.settings import DbSettings
from ota_server.db.voice_settings import DEFAULT_VOICE_SETTINGS

SETTINGS = DbSettings(device_id="dev1", database_url=SecretStr("postgresql+psycopg://u:p@h/d"))


class Stop(BaseException):
    """Ends the loop from the fake sleep (not an Exception, so the loop cannot swallow it)."""


class Harness:
    def __init__(self, cycles: int) -> None:
        self.cycles = cycles
        self.sleeps: list[float] = []
        self.events: list[str] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.events.append("sleep")
        if len(self.sleeps) > self.cycles:
            raise Stop

    async def run(self) -> None:
        with pytest.raises(Stop):
            await loop_module.retention_loop(SETTINGS, sleep=self.sleep)


@pytest.fixture(autouse=True)
def audit_calls(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    def fake(settings: DbSettings) -> RetentionResult:
        calls.append(settings)
        return RetentionResult("ok", 0)

    monkeypatch.setattr(loop_module, "run_audit_retention", fake)
    return calls


def patch_run(monkeypatch: pytest.MonkeyPatch, h: Harness, effects: list[Any]) -> list[Any]:
    calls: list[Any] = []

    def fake(settings: DbSettings) -> RetentionResult:
        calls.append(settings)
        h.events.append("run")
        effect = effects[min(len(calls), len(effects)) - 1]
        if isinstance(effect, BaseException):
            raise effect
        return effect  # type: ignore[no-any-return]

    monkeypatch.setattr(loop_module, "run_retention", fake)
    return calls


def test_first_run_after_60_seconds_through_a_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(cycles=1)
    calls = patch_run(monkeypatch, h, [RetentionResult("ok", 3)])
    threads: list[Any] = []
    real = asyncio.to_thread

    async def spy(func: Any, *args: Any) -> Any:
        threads.append(func)
        return await real(func, *args)

    monkeypatch.setattr(asyncio, "to_thread", spy)
    asyncio.run(h.run())
    assert h.sleeps[0] == 60.0
    assert h.events[:2] == ["sleep", "run"]
    assert calls == [SETTINGS] and len(threads) == 2


def test_then_every_24_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(cycles=2)
    patch_run(monkeypatch, h, [RetentionResult("ok", 0)])
    asyncio.run(h.run())
    assert h.sleeps[:3] == [60.0, 86400.0, 86400.0]


def test_loop_survives_an_exception(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    h = Harness(cycles=2)
    calls = patch_run(monkeypatch, h, [RuntimeError("secret text"), RetentionResult("ok", 1)])
    asyncio.run(h.run())
    assert len(calls) == 2
    assert "RuntimeError" in caplog.text and "secret text" not in caplog.text


def test_cancel_passes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(cycles=1)
    patch_run(monkeypatch, h, [asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(loop_module.retention_loop(SETTINGS, sleep=h.sleep))


def test_audit_phase_runs_after_the_conversation_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(cycles=1)
    patch_run(monkeypatch, h, [RetentionResult("ok", 3)])

    def audit(settings: DbSettings) -> RetentionResult:
        h.events.append("audit")
        return RetentionResult("ok", 1)

    monkeypatch.setattr(loop_module, "run_audit_retention", audit)
    asyncio.run(h.run())
    assert h.events[:3] == ["sleep", "run", "audit"]


def test_audit_phase_runs_when_the_conversation_phase_crashes(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    audit_calls: list[Any],
) -> None:
    caplog.set_level(logging.DEBUG)
    h = Harness(cycles=1)
    patch_run(monkeypatch, h, [RuntimeError("secret text")])
    asyncio.run(h.run())
    assert audit_calls == [SETTINGS]
    assert "retention run crashed (RuntimeError)" in caplog.text
    assert "secret text" not in caplog.text


def test_conversation_phase_result_is_logged_when_audit_crashes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    h = Harness(cycles=1)
    patch_run(monkeypatch, h, [RetentionResult("ok", 3)])

    def boom(settings: DbSettings) -> RetentionResult:
        raise RuntimeError("secret text")

    monkeypatch.setattr(loop_module, "run_audit_retention", boom)
    asyncio.run(h.run())
    assert "retention run: status=ok deleted=3" in caplog.text
    assert "audit retention run crashed (RuntimeError)" in caplog.text
    assert "secret text" not in caplog.text
    assert h.sleeps == [60.0, 86400.0]


@pytest.fixture
def app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", hashlib.sha256(b"t").hexdigest())
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", "")
    monkeypatch.setattr(main_module, "check_startup", lambda: None)
    get_settings.cache_clear()


def spy_tasks(monkeypatch: pytest.MonkeyPatch) -> list["asyncio.Task[None]"]:
    tasks: list[asyncio.Task[None]] = []

    async def idle(settings: DbSettings) -> None:
        await asyncio.sleep(3600)

    real = asyncio.create_task

    def create(coro: Any) -> "asyncio.Task[None]":
        task = real(coro)
        tasks.append(task)
        return task

    async def idle_sync(settings: DbSettings, read_servers: Any) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr(main_module, "retention_loop", idle)
    monkeypatch.setattr(main_module, "registry_sync_loop", idle_sync)
    monkeypatch.setattr(asyncio, "create_task", create)
    return tasks


def test_no_loop_without_database_url(app_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    tasks = spy_tasks(monkeypatch)
    with TestClient(main_module.create_app()):
        pass
    assert tasks == []


def test_loop_with_database_url_is_cancelled_on_exit(
    app_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTA_DATABASE_URL", "postgresql+psycopg://u:p@h/d")
    tasks = spy_tasks(monkeypatch)
    monkeypatch.setattr(main_module, "load_voice_settings", lambda _s: DEFAULT_VOICE_SETTINGS)
    monkeypatch.setattr(main_module, "load_token_hash", lambda _db, env_hash: env_hash)
    with TestClient(main_module.create_app()):
        # the retention loop and the registry sync loop
        assert len(tasks) == 2 and not any(t.done() for t in tasks)
    assert all(t.cancelled() and t.done() for t in tasks)
