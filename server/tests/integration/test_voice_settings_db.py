"""The settings row drives hello and the pipeline arguments (Postgres 16)."""

import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from ota_server import gateway
from ota_server.config import Settings, get_settings
from ota_server.db.voice_settings import load_voice_settings
from ota_server.main import create_app

from .pg_support import AppInstance

TOKEN = "test-token-0123456789abcdef0123456789"


def test_row_drives_hello_and_pipeline_arguments(
    app_instance: AppInstance, admin_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine(admin_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(
            text(
                f"UPDATE {app_instance.schema}.settings "
                "SET language = 'pl', volume = 30, voice = 'x'"
            )
        )
    engine.dispose()
    voice = load_voice_settings(app_instance.app)
    assert (voice.language, voice.volume, voice.voice, voice.source) == ("pl", 30, "x", "db")

    monkeypatch.setattr("ota_server.main.load_voice_settings", lambda _s: voice)
    monkeypatch.setattr("ota_server.main.check_startup", lambda: None)
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", "")
    digest = hashlib.sha256(TOKEN.encode()).hexdigest()
    settings = Settings(device_id="test", device_token_sha256=digest, _env_file=None)  # type: ignore[call-arg]
    monkeypatch.setattr("ota_server.main.get_settings", lambda: settings)
    monkeypatch.setattr("ota_server.main.DbSettings", lambda: app_instance.app)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    gateway.slot = gateway.SessionSlot()
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app) as client, client.websocket_connect("/v1/device", headers=headers) as ws:
        ws.send_json({"type": "hello", "proto": 1, "fw": "test", "device_id": "test"})
        frame = ws.receive_json()
        assert app.state.voice_settings == voice
    assert (frame["language"], frame["volume"]) == ("pl", 30)
