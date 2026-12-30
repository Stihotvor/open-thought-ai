"""lifespan loads the voice settings snapshot once and hands it to the reply source."""

import asyncio
import functools
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI

from ota_server import main
from ota_server.config import get_settings
from ota_server.db.voice_settings import (
    DEFAULT_VOICE_SETTINGS,
    VoiceSettings,
    VoiceSettingsError,
)
from ota_server.session import echo


def sync(test: Callable[..., Coroutine[Any, Any, None]]) -> Callable[..., None]:
    """Run an async test body; the project has no asyncio pytest plugin."""

    @functools.wraps(test)
    def run(*args: Any, **kwargs: Any) -> None:
        asyncio.run(test(*args, **kwargs))

    return run


ROW = VoiceSettings("pl", "x", "secret text", 30, "db", datetime(2026, 1, 2, tzinfo=UTC))


@asynccontextmanager
async def no_task(*_args: Any) -> AsyncIterator[None]:
    yield None


async def no_mcp(*_args: Any) -> list[Any]:
    return []


@pytest.fixture(autouse=True)
def stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    monkeypatch.delenv("OTA_PIPELINE", raising=False)
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(main, "check_startup", lambda: None)
    monkeypatch.setattr(main, "start_mcp_sources", no_mcp)
    monkeypatch.setattr(main, "retention_task", no_task)
    monkeypatch.setattr(main, "registry_sync_task", no_task)


def stub_loader(monkeypatch: pytest.MonkeyPatch, voice: VoiceSettings) -> None:
    monkeypatch.setattr(main, "load_voice_settings", lambda _s: voice)


async def run_lifespan() -> FastAPI:
    app = FastAPI()
    async with main.lifespan(app):
        pass
    return app


@sync
async def test_no_database_url_gives_defaults(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=main.log.name)
    app = await run_lifespan()
    assert app.state.voice_settings == DEFAULT_VOICE_SETTINGS
    assert "source=default" in caplog.text


@sync
async def test_row_reaches_the_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_PIPELINE", "voice")
    get_settings.cache_clear()
    stub_loader(monkeypatch, ROW)
    monkeypatch.setattr(main, "voice_roles", lambda _env, _language: {})
    monkeypatch.setattr(main, "ModelClient", lambda roles, http: "client")

    @asynccontextmanager
    async def http() -> AsyncIterator[str]:
        yield "http"

    monkeypatch.setattr(main, "make_http_client", http)
    app = FastAPI()
    async with main.lifespan(app):
        pipeline = app.state.reply_source
        assert (pipeline.language, pipeline.voice, pipeline.extra) == ("pl", "x", "secret text")
        assert app.state.voice_settings is ROW


@sync
async def test_echo_mode_keeps_the_row(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_loader(monkeypatch, ROW)
    app = FastAPI()
    async with main.lifespan(app):
        assert app.state.reply_source is echo
        assert (app.state.voice_settings.language, app.state.voice_settings.volume) == ("pl", 30)


@sync
async def test_start_reply_source_echo_without_roles() -> None:
    async with AsyncExitStack() as stack:
        source = await main.start_reply_source(get_settings(), ROW, stack)
    assert source is echo


@sync
async def test_log_line_has_no_prompt_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=main.log.name)
    stub_loader(monkeypatch, ROW)
    await run_lifespan()
    assert "source=db" in caplog.text
    assert "2026-01-02" in caplog.text
    assert "language=pl" in caplog.text and "volume=30" in caplog.text
    assert "secret text" not in caplog.text


@sync
async def test_missing_row_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_s: Any) -> VoiceSettings:
        raise VoiceSettingsError("settings row missing")

    monkeypatch.setattr(main, "load_voice_settings", broken)
    with pytest.raises(VoiceSettingsError):
        await run_lifespan()
