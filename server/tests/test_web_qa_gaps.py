"""Web pages QA gaps: cases that the other test_web_* files do not cover (issue #35)."""

import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jinja2 import UndefinedError
from pydantic import SecretStr
from web_auth_support import HASH, bypass_session

from ota_server.config import Settings, get_settings
from ota_server.db.settings import DbSettings
from ota_server.hub.types import ToolSpec
from ota_server.main import create_app
from ota_server.web import page_data, queries

DIGEST = "0" * 64
CONV = uuid.UUID(int=5)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
FIVE = ("/", "/mcp", "/tools", "/settings", "/history")
SIX = (*FIVE, f"/history/{CONV}")
HEADERS = {
    "content-security-policy": (
        "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",  # no-referrer makes a browser post Origin: null
    "cache-control": "no-store",
}


class FakeSource:
    def __init__(self, name: str, specs: list[ToolSpec]) -> None:
        self.name = name
        self._specs = specs

    def specs(self) -> list[ToolSpec]:
        return list(self._specs)

    async def call(self, tool: str, args: dict[str, Any]) -> None:
        return None


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    monkeypatch.delenv("OTA_MCP_SERVERS_FILE", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def app_and_client(peer: str = "127.0.0.1") -> tuple[FastAPI, TestClient]:
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    bypass_session(app)
    app.state.mcp_sources = []
    return app, TestClient(app, client=(peer, 5000), raise_server_exceptions=False)


def write_servers(path: Path, text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    path.write_text(text)
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", str(path))
    get_settings.cache_clear()


def test_qa_002_loopback_ipv6_reaches_tools_page() -> None:
    assert app_and_client("::1")[1].get("/tools").status_code == 200


def test_qa_001_html_content_type() -> None:
    response = app_and_client()[1].get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("peer", ["192.168.1.50", "10.0.0.9"])
def test_qa_003_008_lan_client_gets_404_on_all_six_routes(peer: str) -> None:
    client = app_and_client(peer)[1]
    assert [client.get(p).status_code for p in SIX] == [404] * 6


def test_qa_004_forged_header_on_settings_page() -> None:
    client = app_and_client("192.168.1.50")[1]
    assert client.get("/settings", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 404


def test_qa_005_no_client_address_on_mcp_page() -> None:
    app = app_and_client()[0]

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        await app({**scope, "client": None}, receive, send)

    assert TestClient(no_peer).get("/mcp").status_code == 404


def test_qa_006_007_gateway_address_in_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_ALLOWED_CLIENTS", "127.0.0.1,::1,172.18.0.1")
    assert app_and_client("172.18.0.1")[1].get("/").status_code == 200
    monkeypatch.setenv("OTA_WEB_ALLOWED_CLIENTS", "127.0.0.1,::1")
    assert app_and_client("172.18.0.1")[1].get("/").status_code == 404


def test_qa_010_035_web_off_keeps_websocket_and_health(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_ENABLED", "false")
    app = create_app(Settings())  # type: ignore[call-arg]
    client = TestClient(app)
    assert client.get("/healthz").json() == {"status": "ok"}
    with client.websocket_connect("/v1/device") as ws:  # accepted, then closed for the token
        ws.close()


def test_qa_013_security_headers_on_five_pages() -> None:
    client = app_and_client()[1]
    for path in FIVE:
        response = client.get(path)
        assert response.status_code == 200, path
        for name, value in HEADERS.items():
            assert response.headers[name] == value, (path, name)


def test_qa_014_security_headers_on_lan_404() -> None:
    response = app_and_client("192.168.1.50")[1].get("/")
    assert response.status_code == 404
    for name, value in HEADERS.items():
        assert response.headers[name] == value


class BrokenTemplates:
    def TemplateResponse(self, *args: Any, **kwargs: Any) -> None:  # noqa: N802
        raise UndefinedError("secret detail")


def test_qa_015_017_036_template_error(caplog: pytest.LogCaptureFixture) -> None:
    app, client = app_and_client()
    app.state.web_templates = BrokenTemplates()
    caplog.set_level(logging.INFO)
    response = client.get("/mcp")
    assert response.status_code == 500
    for name, value in HEADERS.items():
        assert response.headers[name] == value
    assert "Traceback" not in response.text
    assert "secret detail" not in response.text
    assert "UndefinedError" in caplog.text
    assert "secret detail" not in caplog.text
    assert client.get("/healthz").json() == {"status": "ok"}


def test_qa_022_quotes_in_tool_name_are_escaped() -> None:
    app, client = app_and_client()
    name = 'x" onmouseover="alert(1)'
    app.state.mcp_sources = [FakeSource("srv", [ToolSpec("srv", name, "d", {}, False)])]
    body = client.get("/tools").text
    assert "&#34;" in body or "&quot;" in body  # jinja writes &#34; for a double quote
    assert 'onmouseover="' not in body


def fake_db(monkeypatch: pytest.MonkeyPatch, app: FastAPI, counts: dict[str, int]) -> None:
    class Conn:
        pass

    @contextmanager
    def conn_ctx() -> Iterator[Conn]:
        counts["open"] += 1
        try:
            yield Conn()
        finally:
            counts["closed"] += 1

    def opener() -> Callable[[DbSettings], AbstractContextManager[Any]]:
        return lambda _s: conn_ctx()

    app.dependency_overrides[page_data.conn_factory] = opener
    app.dependency_overrides[page_data.db_settings] = lambda: DbSettings(
        device_id="test", database_url=SecretStr("postgresql://u:p@h/d")
    )
    monkeypatch.setattr(queries, "list_conversations", lambda _c, cur: [])
    monkeypatch.setattr(queries, "conversation_exists", lambda _c, _i: False)
    monkeypatch.setattr(queries, "fetch_settings", lambda _c: None)


def test_qa_046_turn_of_exactly_500_has_no_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    app, client = app_and_client()
    fake_db(monkeypatch, app, {"open": 0, "closed": 0})
    monkeypatch.setattr(queries, "conversation_exists", lambda _c, _i: True)
    row = {"id": 1, "role": "user", "content": "y" * 500, "stored_truncated": False}
    row |= dict.fromkeys(("error_code", "latency_ms", "provider_model", "tool_calls"))
    monkeypatch.setattr(queries, "list_turns", lambda _c, _i, _a: [{**row, "created_at": NOW}])
    body = client.get(f"/history/{CONV}").text
    assert "y" * 500 in body
    assert "truncated" not in body


def test_qa_052_sql_text_in_cursor_and_id(monkeypatch: pytest.MonkeyPatch) -> None:
    app, client = app_and_client()
    fake_db(monkeypatch, app, {"open": 0, "closed": 0})
    seen: list[object] = []

    def fake_list(_conn: object, cur: object) -> list[object]:
        seen.append(cur)
        return []

    monkeypatch.setattr(queries, "list_conversations", fake_list)
    assert client.get("/history", params={"cursor": "'; DROP TABLE turn;--"}).status_code == 200
    assert seen == [None]
    assert client.get("/history/' OR 1=1").status_code == 404


def test_qa_053_repeated_requests_leave_no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    app, client = app_and_client()
    counts = {"open": 0, "closed": 0}
    fake_db(monkeypatch, app, counts)
    bodies = {client.get("/history").text for _ in range(10)}
    assert len(bodies) == 1
    assert counts == {"open": 10, "closed": 10}


def test_qa_055_post_to_settings_without_csrf_is_refused() -> None:
    client = app_and_client()[1]
    assert client.post("/settings", data={"language": "xx"}).status_code == 403


@pytest.mark.parametrize("text", ["[]", ""])
def test_qa_067_068_empty_servers_file(
    text: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    write_servers(tmp_path / "servers.json", text, monkeypatch)
    response = app_and_client()[1].get("/mcp")
    assert response.status_code == 200
    assert "No MCP servers configured" in response.text


def test_qa_067_live_server_with_zero_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = '[{"name": "empty", "transport": "http", "url": "https://x.example/mcp", "tools": {}}]'
    write_servers(tmp_path / "servers.json", entry, monkeypatch)
    app, client = app_and_client()
    app.state.mcp_sources = [FakeSource("empty", [])]
    body = client.get("/mcp").text
    assert "empty" in body
    assert "not connected" in body
