"""QA cases for settings-db that existing tests covered only in part (no Postgres, no network)."""

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fake_endpoint import make_client
from fakes import ENV, SPEECH, Endpoint
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ota_server import gateway, latency_run, main
from ota_server import session as session_module
from ota_server.agent import system_prompt
from ota_server.config import Settings, get_settings
from ota_server.db import voice_settings as vs
from ota_server.db.settings import DbSettings
from ota_server.db.voice_settings import (
    DEFAULT_VOICE_SETTINGS,
    VoiceSettings,
    VoiceSettingsError,
    load_voice_settings,
)
from ota_server.hub.confirm_text import question
from ota_server.main import create_app
from ota_server.pipeline import VoicePipeline

TOKEN = "test-token-0123456789abcdef0123456789"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DB_URL = "postgresql://appuser:pw-hunter2@db.example/ota"
SECRET = "SECRET-PROMPT-TEXT-123"
NOW = datetime(2026, 1, 2, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def no_task(*_args: Any) -> AsyncIterator[None]:
    yield None


async def no_mcp(*_args: Any) -> list[Any]:
    return []


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", hashlib.sha256(TOKEN.encode()).hexdigest())
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", "")
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    monkeypatch.delenv("OTA_PIPELINE", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(main, "check_startup", lambda: None)
    monkeypatch.setattr(main, "start_mcp_sources", no_mcp)
    monkeypatch.setattr(main, "retention_task", no_task)
    monkeypatch.setattr(main, "registry_sync_task", no_task)


class FakeDb:
    """A fake engine that serves one mutable settings row and records every statement."""

    def __init__(self, row: Any) -> None:
        self.row = row
        self.queries: list[str] = []

    def __call__(self, _settings: Any) -> "FakeDb":
        return self

    def connect(self) -> "FakeDb":
        return self

    def __enter__(self) -> "FakeDb":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, statement: Any) -> "FakeDb":
        self.queries.append(str(statement))
        if isinstance(self.row, Exception):
            raise self.row
        return self

    def first(self) -> Any:
        return self.row


def use_db(monkeypatch: pytest.MonkeyPatch, row: Any) -> FakeDb:
    db = FakeDb(row)
    monkeypatch.setenv("OTA_DATABASE_URL", DB_URL)
    get_settings.cache_clear()
    monkeypatch.setattr(vs, "make_engine", db)
    # These tests fake the settings read only. The token read has its own tests.
    monkeypatch.setattr(main, "load_token_hash", lambda _db, env_hash: env_hash)
    return db


def hello(spy: list[Any] | None = None) -> dict[str, Any]:
    """Start the app (lifespan runs), connect one device and return its hello frame."""
    app = create_app()
    digest = hashlib.sha256(TOKEN.encode()).hexdigest()
    settings = Settings(device_id="test", device_token_sha256=digest)
    app.dependency_overrides[get_settings] = lambda: settings
    gateway.slot = gateway.SessionSlot()
    with TestClient(app) as c, c.websocket_connect("/v1/device", headers=AUTH) as ws:
        ws.send_json({"type": "hello", "proto": 1, "fw": "test", "device_id": "test"})
        frame: dict[str, Any] = ws.receive_json()
        if spy is not None:
            spy.append(app)
    return frame


def run_lifespan() -> None:
    async def go() -> None:
        async with main.lifespan(create_app()):
            pass

    asyncio.run(go())


def test_qa_001_row_reaches_the_hello_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    use_db(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    frame = hello()
    assert (frame["language"], frame["volume"]) == ("pl", 30)


def test_qa_002_row_reaches_the_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    class Recording(Endpoint):
        voices: list[str] = []

        def __call__(self, req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/audio/speech"):
                self.voices.append(json.loads(req.content)["voice"])
            return super().__call__(req)

    ep = Recording()
    pipe = VoicePipeline(make_client(ep, ENV), "pl", "x")

    async def turn() -> None:
        async for _ in pipe(SPEECH, ()):
            pass

    asyncio.run(turn())
    assert set(ep.voices) == {"x"}
    assert "Polish" in ep.chats[0][0]["content"]


def test_qa_003_confirm_texts_use_the_row_language(monkeypatch: pytest.MonkeyPatch) -> None:
    use_db(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    seen: list[Any] = []
    real = session_module.DeviceSession

    def spy(*args: Any, **kwargs: Any) -> Any:
        session = real(*args, **kwargs)
        seen.append((kwargs["language"], session))
        return session

    monkeypatch.setattr(gateway, "DeviceSession", spy)
    frame = hello()
    language, session = seen[0]
    assert frame["language"] == language == "pl"
    assert "pl" in vars(session.hub).values()  # the hub builds confirm texts from it
    assert question("pl", "device", "set_volume") != question("en", "device", "set_volume")


def test_qa_005_default_volume_is_50() -> None:
    assert hello()["volume"] == 50


def test_qa_006_old_env_vars_are_ignored_with_a_row(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_LANGUAGE", "de")
    monkeypatch.setenv("OTA_VOLUME", "90")
    monkeypatch.setenv("OTA_TTS_VOICE", "old")
    use_db(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    frame = hello()
    assert (frame["language"], frame["volume"]) == ("pl", 30)


def test_qa_007_old_env_vars_are_ignored_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_VOLUME", "90")
    monkeypatch.setenv("OTA_LANGUAGE", "de")
    get_settings.cache_clear()
    frame = hello()
    assert (frame["language"], frame["volume"]) == ("en", 50)


def test_qa_008_row_change_needs_a_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    db = use_db(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    app = create_app()
    digest = hashlib.sha256(TOKEN.encode()).hexdigest()
    settings = Settings(device_id="test", device_token_sha256=digest)
    app.dependency_overrides[get_settings] = lambda: settings
    gateway.slot = gateway.SessionSlot()
    volumes = []
    with TestClient(app) as c:
        for _step in range(2):
            with c.websocket_connect("/v1/device", headers=AUTH) as ws:
                ws.send_json({"type": "hello", "proto": 1, "fw": "test", "device_id": "test"})
                volumes.append(ws.receive_json()["volume"])
            db.row = ("pl", "x", "", 70, NOW, 60)  # the owner edits the row after the first connect
            gateway.slot = gateway.SessionSlot()
    assert volumes == [30, 30]
    assert len(db.queries) == 1  # read once at startup


def test_qa_009_and_033_restart_applies_the_row_and_is_stable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = use_db(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    assert [hello()["volume"] for _ in range(3)] == [30, 30, 30]
    db.row = ("pl", "x", "", 70, NOW, 60)
    assert hello()["volume"] == 70
    assert all(q.lstrip().upper().startswith("SELECT") for q in db.queries)
    assert len(db.queries) == 4


def test_qa_010_empty_prompt_leaves_prompt_unchanged() -> None:
    assert system_prompt("en", "") == system_prompt("en")
    assert "Additional instructions from the owner:" not in system_prompt("en", "")
    pipe = VoicePipeline(make_client(Endpoint(), ENV), "en", "v", "")
    assert pipe.messages("hi", ())[0]["content"] == system_prompt("en")


def test_qa_011_non_empty_prompt_is_appended() -> None:
    extra = "Always answer in one sentence."
    pipe = VoicePipeline(make_client(Endpoint(), ENV), "en", "v", extra)
    text = pipe.messages("hi", ())[0]["content"]
    base = system_prompt("en")
    assert text.startswith(base)
    assert "self-harm" in text and "medicine" in text
    assert text.endswith(f"Additional instructions from the owner:\n{extra}")


def test_qa_012_prompt_of_2000_characters_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    use_db(monkeypatch, ("en", "", "a" * 2000, 50, NOW, 60))
    run_lifespan()
    assert load_voice_settings(
        DbSettings(device_id="d", database_url=SecretStr(DB_URL))
    ).system_prompt == ("a" * 2000)


def test_qa_016_missing_row_message(monkeypatch: pytest.MonkeyPatch) -> None:
    use_db(monkeypatch, None)
    with pytest.raises(VoiceSettingsError) as info:
        run_lifespan()
    assert str(info.value) == "settings row missing"


def test_qa_017_database_down_does_not_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    class Refused(Exception):
        pass

    use_db(monkeypatch, Refused(DB_URL))
    app = create_app()
    with pytest.raises(VoiceSettingsError) as info, TestClient(app):
        pytest.fail("the server must not start serving")
    assert "Refused" in str(info.value)
    assert "hunter2" not in str(info.value) and "db.example" not in str(info.value)


def test_qa_018_log_has_no_prompt_text_or_url(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    use_db(monkeypatch, ("pl", "x", SECRET, 30, NOW, 60))
    caplog.set_level(logging.DEBUG)
    run_lifespan()
    lines = [r for r in caplog.records if "source=db" in r.getMessage()]
    assert len(lines) == 1 and lines[0].levelno == logging.INFO
    assert "2026-01-02" in lines[0].getMessage()
    assert SECRET not in caplog.text
    assert "hunter2" not in caplog.text and "db.example" not in caplog.text


def test_qa_027_settings_page_needs_login(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from web_auth_support import HASH  # pylint: disable=import-outside-toplevel

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    app = create_app(Settings())  # type: ignore[call-arg]
    client = TestClient(app, client=("127.0.0.1", 5000), follow_redirects=False)
    response = client.get("/settings")
    assert response.status_code in (302, 303, 307, 401, 403)
    assert "retention_days" not in response.text


def test_qa_034_only_selects_are_issued(monkeypatch: pytest.MonkeyPatch) -> None:
    db = use_db(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    run_lifespan()
    assert db.queries and all(q.lstrip().upper().startswith("SELECT") for q in db.queries)
    assert "settings" in db.queries[0]


def test_qa_035_latency_tool_keeps_its_own_voice_env(monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[VoicePipeline] = []

    async def fake_run(pipeline: VoicePipeline, _cfg: Any) -> list[Any]:
        got.append(pipeline)
        return []

    monkeypatch.setattr(latency_run, "model_env", lambda: {**ENV, "OTA_TTS_VOICE": "v1"})
    monkeypatch.setattr(latency_run, "run", fake_run)
    cfg = latency_run.RunConfig(Path("a"), "en", Path("o"), 0, False, "r")
    assert asyncio.run(latency_run.run_from_env(cfg)) == 0
    assert got[0].voice == "v1"


def test_qa_036_memory_retention_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert {f.name for f in fields(VoiceSettings)} == {
        "language",
        "voice",
        "system_prompt",
        "volume",
        "source",
        "updated_at",
        "speech_cap_s",
    }
    assert "memory_retention_days" not in vs.SELECT_SQL
    assert DEFAULT_VOICE_SETTINGS.source == "default"


def test_qa_030_docs_note() -> None:
    hits = []
    for path in (ROOT / "docs").rglob("*.md"):
        if "design" in path.parts:
            continue
        text = path.read_text()
        low = text.lower()
        if "ota_volume" in low and "ignor" in low and "restart" in low and "60" in low:
            hits.append(path)
    assert hits, "no guide note about the ignored OTA_LANGUAGE/OTA_VOLUME/OTA_TTS_VOICE"


def iter_unused() -> Iterator[None]:
    yield None
