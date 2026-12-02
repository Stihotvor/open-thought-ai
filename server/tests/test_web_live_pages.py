"""Web pages T4: status, MCP servers and tools pages from the live registry."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from web_auth_support import HASH, bypass_session

from ota_server.config import Settings, get_settings
from ota_server.hub.types import ToolSpec
from ota_server.main import create_app
from ota_server.mcp.config import McpServerConfig
from ota_server.web import page_data, page_mcp, queries

DIGEST = "0" * 64
PIN = "sha256:" + "a" * 64
SCRIPT = "<script>alert(1)</script>"


class FakeConn:
    def __init__(self, fail: bool) -> None:
        self.fail = fail

    def execute(self, statement: Any) -> None:
        if self.fail:
            raise OperationalError("SELECT 1", {}, Exception("down"))


class FakeSource:
    def __init__(self, name: str, specs: list[ToolSpec]) -> None:
        self.name = name
        self._specs = specs
        self.calls = 0

    def specs(self) -> list[ToolSpec]:
        return list(self._specs)

    async def call(self, tool: str, args: dict[str, Any]) -> None:
        self.calls += 1


def spec(
    source: str, name: str, description: str = "does a thing", confirm: bool = True
) -> ToolSpec:
    return ToolSpec(source, name, description, {}, confirm)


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


def servers_file(
    tmp_path: Path, entries: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "servers.json"
    path.write_text(json.dumps(entries))
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", str(path))
    get_settings.cache_clear()


def remote(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "transport": "http", "url": "https://x.example/mcp", "tools": {}, **extra}


def make_client(sources: list[FakeSource] | None = None) -> TestClient:
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    bypass_session(app)
    app.state.mcp_sources = sources or []

    class Peer:
        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] == "http":
                scope = {**scope, "client": ("127.0.0.1", 5000)}
            await app(scope, receive, send)

    return TestClient(Peer())


def fake_db(monkeypatch: pytest.MonkeyPatch, fail: bool) -> None:
    @contextmanager
    def db_conn(settings: Any) -> Iterator[FakeConn]:
        yield FakeConn(fail)

    monkeypatch.setattr(page_data, "db_conn", db_conn)
    monkeypatch.setenv("OTA_DATABASE_URL", "postgresql://u:p@h/d")


def test_status_database_down(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_db(monkeypatch, fail=True)
    response = make_client().get("/")
    assert response.status_code == 200
    assert "database: unavailable" in response.text


def test_status_without_database_url() -> None:
    response = make_client().get("/")
    assert response.status_code == 200
    assert "database: not configured" in response.text


def test_status_content(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    servers_file(tmp_path, [remote("a"), remote("b")], monkeypatch)
    fake_db(monkeypatch, fail=False)
    live = FakeSource("a", [spec("a", f"t{i}") for i in range(5)])
    body = make_client([live]).get("/").text
    assert "database: ok" in body
    assert "configured servers: 2" in body
    assert "live servers: 1" in body
    assert "tools: 5" in body
    assert "version: " in body
    assert "pipeline: echo" in body


def test_configured_server_not_live(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    servers_file(tmp_path, [remote("gone")], monkeypatch)
    body = make_client().get("/mcp").text
    assert "gone" in body
    assert "not connected" in body


def test_no_servers() -> None:
    assert "No MCP servers configured" in make_client().get("/mcp").text


def test_no_secret_on_mcp_page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MCP_SECRET_X", "s3cret")
    entries = [
        remote("web", headers={"X-Api": "MCP_SECRET_X"}),
        {
            "name": "local",
            "transport": "stdio",
            "command": "run-it",
            "args": ["--arg-marker"],
            "env": {"MODE": "e3cret"},
            "tools": {},
        },
    ]
    servers_file(tmp_path, entries, monkeypatch)
    body = make_client().get("/mcp").text
    assert "X-Api" in body
    assert "MCP_SECRET_X" in body
    for hidden in ("s3cret", "e3cret", "--arg-marker"):
        assert hidden not in body


def test_tools_list_without_calls() -> None:
    source = FakeSource(
        "srv", [spec("srv", "ask", "asks", True), spec("srv", "peek", "peeks", False)]
    )
    body = make_client([source]).get("/tools").text
    assert "srv__ask" in body
    assert "asks" in body
    assert "peeks" in body
    assert "confirm: yes" in body
    assert "confirm: no" in body
    assert source.calls == 0


def test_no_tools() -> None:
    assert "No tools" in make_client().get("/tools").text


def test_hostile_text(monkeypatch: pytest.MonkeyPatch) -> None:
    config = McpServerConfig(SCRIPT, "http", url="https://x.example/mcp")
    monkeypatch.setattr(page_mcp, "load_servers", lambda path: [config])
    source = FakeSource(SCRIPT, [spec(SCRIPT, "t", SCRIPT)])
    client = make_client([source])
    for path in ("/mcp", "/tools"):
        body = client.get(path).text
        assert "<script>" not in body
        assert "&lt;script&gt;" in body


STORED = [
    {"server": "srv", "name": "ask", "confirm": True, "stale": False},
    {"server": "srv", "name": "old", "confirm": True, "stale": True},
    {"server": "srv", "name": "idle", "confirm": False, "stale": False},
]


def test_tools_page_marks_stale_and_not_live(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_db(monkeypatch, fail=False)
    monkeypatch.setattr(queries, "stored_tools", lambda conn: STORED)
    body = make_client([FakeSource("srv", [spec("srv", "ask")])]).get("/tools").text
    assert body.count("srv__ask") == 1  # the live tool is not listed twice
    assert "srv__old" in body and "stale" in body
    assert "srv__idle" in body and "not live" in body


def test_tools_page_without_the_database_still_lists_live_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @contextmanager
    def down(settings: Any) -> Iterator[None]:
        raise HTTPException(status_code=503, detail="Database unavailable")
        yield

    monkeypatch.setattr(page_data, "db_conn", down)
    monkeypatch.setenv("OTA_DATABASE_URL", "postgresql://u:p@h/d")
    response = make_client([FakeSource("srv", [spec("srv", "ask")])]).get("/tools")
    assert response.status_code == 200 and "srv__ask" in response.text
