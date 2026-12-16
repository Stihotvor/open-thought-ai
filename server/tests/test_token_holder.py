"""TokenHolder and the gateway's use of it (T5)."""

import asyncio
import hashlib
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect

from ota_server import gateway
from ota_server.config import Settings, get_settings
from ota_server.db.settings import DbSettings
from ota_server.hub import token_holder
from ota_server.hub.token_holder import TokenHolder, load_token_hash
from ota_server.main import create_app
from ota_server.protocol import Close

OLD = "old-token-0123456789abcdef0123456789"
NEW = "new-token-0123456789abcdef0123456789"
HELLO = {"type": "hello", "proto": 1, "fw": "test", "device_id": "test"}


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", sha(OLD))
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", "")


@pytest.fixture
def app() -> Iterator[FastAPI]:
    application = create_app()
    settings = Settings(device_id="test", device_token_sha256=sha(OLD))
    application.dependency_overrides[get_settings] = lambda: settings
    get_settings.cache_clear()
    gateway.slot = gateway.SessionSlot()
    yield application


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def rejected(client: TestClient, token: str) -> bool:
    with client.websocket_connect("/v1/device", headers=headers(token)) as ws:
        try:
            ws.receive_json()
        except WebSocketDisconnect as exc:
            return exc.code == Close.BAD_TOKEN
    return False


def accepted(client: TestClient, token: str) -> bool:
    with client.websocket_connect("/v1/device", headers=headers(token)) as ws:
        ws.send_json(HELLO)
        return bool(ws.receive_json()["type"] == "hello")


def test_holder_prefers_db_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_holder, "read_db_hash", lambda _s: sha(NEW))
    db = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
    assert TokenHolder(load_token_hash(db, sha(OLD))).value() == sha(NEW)


def test_holder_falls_back_to_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_holder, "read_db_hash", lambda _s: None)
    db = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
    assert load_token_hash(db, sha(OLD)) == sha(OLD)
    no_db = DbSettings(device_id="test", database_url=None)
    assert load_token_hash(no_db, sha(OLD)) == sha(OLD)


def test_gateway_reads_holder_on_connect(app: FastAPI) -> None:
    with TestClient(app) as client:
        app.state.token_holder.set(sha(NEW))
        assert accepted(client, NEW)


def test_old_token_rejected_after_set(app: FastAPI) -> None:
    with TestClient(app) as client:
        app.state.token_holder.set(sha(NEW))
        assert rejected(client, OLD)
        assert accepted(client, NEW)


def test_gateway_without_holder_uses_settings(app: FastAPI) -> None:
    with TestClient(app) as client:
        del app.state.token_holder
        assert accepted(client, OLD)


class FakeSocket:
    def __init__(self, fail: bool = False) -> None:
        self.codes: list[int] = []
        self.fail = fail

    async def close(self, code: int) -> None:
        if self.fail:
            raise RuntimeError("closed")
        self.codes.append(code)


def test_close_current_closes_socket() -> None:
    slot = gateway.SessionSlot()
    ws = FakeSocket()
    slot.ws = ws  # type: ignore[assignment]
    asyncio.run(slot.close_current(1000))
    assert ws.codes == [1000] and slot.ws is None
    asyncio.run(slot.close_current(1000))  # nothing to close


def test_close_current_ignores_closed_socket() -> None:
    slot = gateway.SessionSlot()
    slot.ws = FakeSocket(fail=True)  # type: ignore[assignment]
    asyncio.run(slot.close_current(1000))
    assert slot.ws is None


def test_live_socket_gets_normal_close(app: FastAPI) -> None:
    with (
        TestClient(app) as client,
        client.websocket_connect("/v1/device", headers=headers(OLD)) as ws,
    ):
        ws.send_json(HELLO)
        assert ws.receive_json()["type"] == "hello"
        client.portal.call(gateway.slot.close_current, 1000)  # type: ignore[union-attr]
        with pytest.raises(WebSocketDisconnect) as info:
            ws.receive_json()
        assert info.value.code == 1000
