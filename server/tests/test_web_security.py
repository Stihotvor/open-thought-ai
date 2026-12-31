"""Web pages T6: rules that hold on all five pages (escaping, secrets, template lint, headers)."""

import json
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import HASH, bypass_session

from ota_server.config import Settings, get_settings
from ota_server.db.settings import DbSettings
from ota_server.hub.types import ToolSpec
from ota_server.main import create_app
from ota_server.mcp.config import McpServerConfig
from ota_server.web import page_data, page_mcp, queries

SCRIPT = "<script>alert(1)</script>"
DIGEST = "ab" * 32
DB_SECRET = "dbpass-9f3k"
DB_URL = f"postgresql://user:{DB_SECRET}@db-host-77.example/ota"
HEADER_SECRET = "header-secret-5521"
ENV_SECRET = "stdio-env-secret-8841"
CONV = uuid.UUID(int=9)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
TEMPLATES = Path(__file__).resolve().parent.parent / "src/ota_server/web/templates"
FORBIDDEN = ("|safe", "Markup(", "<script", "style=")
SCRIPT_TAG = re.compile(r"<script type=\"module\" src=\"/static/[a-z0-9/._-]+\"></script>")
PAGES = ("/", "/mcp", "/tools", "/settings", "/history", f"/history/{CONV}")


class FakeSource:
    def __init__(self, name: str) -> None:
        self.name = name

    def specs(self) -> list[ToolSpec]:
        return [ToolSpec(self.name, "t", SCRIPT, {}, True)]

    async def call(self, tool: str, args: dict[str, Any]) -> None:
        return None


class FakeConn:
    def execute(self, statement: Any) -> None:
        return None


@contextmanager
def fake_conn(_settings: Any) -> Iterator[FakeConn]:
    yield FakeConn()


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.setenv("OTA_DATABASE_URL", DB_URL)
    monkeypatch.setenv("MCP_HDR", HEADER_SECRET)
    entries = [
        {
            "name": "remote",
            "transport": "http",
            "url": "https://x.example/mcp",
            "headers": {"X-Api": "MCP_HDR"},
            "tools": {},
        },
        {
            "name": "local",
            "transport": "stdio",
            "command": "run-it",
            "args": [],
            "env": {"MODE": ENV_SECRET},
            "tools": {},
        },
    ]
    path = tmp_path / "servers.json"
    path.write_text(json.dumps(entries))
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", str(path))
    monkeypatch.setattr(page_data, "db_conn", fake_conn)
    monkeypatch.setattr(queries, "list_conversations", lambda _c, _cur: [])
    monkeypatch.setattr(queries, "conversation_exists", lambda _c, _i: True)
    monkeypatch.setattr(
        queries,
        "list_turns",
        lambda _c, _i, _a: [
            {
                "id": 1,
                "role": "user",
                "content": SCRIPT,
                "stored_truncated": False,
                "created_at": NOW,
                **dict.fromkeys(("error_code", "latency_ms", "provider_model", "tool_calls")),
            }
        ],
    )
    monkeypatch.setattr(queries, "fetch_settings", lambda _c: None)
    monkeypatch.setattr(queries, "stored_tools", lambda _c: [])
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make_client() -> TestClient:
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    bypass_session(app)
    app.state.mcp_sources = [FakeSource(SCRIPT)]

    def opener() -> Callable[[DbSettings], AbstractContextManager[Any]]:
        return lambda _s: fake_conn(_s)

    app.dependency_overrides[page_data.conn_factory] = opener
    app.dependency_overrides[page_data.db_settings] = lambda: DbSettings(
        device_id="test", database_url=SecretStr(DB_URL)
    )
    return TestClient(app, client=("127.0.0.1", 5000), raise_server_exceptions=False)


def test_escaped_script_in_three_places(monkeypatch: pytest.MonkeyPatch) -> None:
    # config validation rejects a hostile name, so it can only reach the page via a source
    config = McpServerConfig(SCRIPT, "http", url="https://x.example/mcp")
    monkeypatch.setattr(page_mcp, "load_servers", lambda _p: [config])
    client = make_client()
    for path in (f"/history/{CONV}", "/tools", "/mcp"):
        body = client.get(path).text
        assert "&lt;script&gt;" in body, path
        assert "<script>alert(1)" not in body, path
        assert "<script" not in body, path


def test_no_secret_on_any_page() -> None:
    client = make_client()
    secrets = (DB_SECRET, DB_URL, "db-host-77", HEADER_SECRET, ENV_SECRET, DIGEST)
    for path in PAGES:
        response = client.get(path)
        assert response.status_code == 200, path
        for secret in secrets:
            assert secret not in response.text, (path, secret)


def lint(text: str) -> list[str]:
    text = SCRIPT_TAG.sub("", text)  # an own module file under /static (flasher page, T12)
    return [bad for bad in FORBIDDEN if bad in text]


def test_templates_pass_lint() -> None:
    files = sorted(TEMPLATES.rglob("*"))
    assert [f for f in files if f.is_file()]
    for file in files:
        if file.is_file():
            assert lint(file.read_text()) == [], file.name


def test_lint_catches_bad_samples() -> None:
    for bad in FORBIDDEN:
        assert lint(f"<p>{{{{ x {bad} }}}}</p>") == [bad]
    assert lint("<p>{{ x }}</p>") == []


def test_headers_on_404_and_500() -> None:
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    bypass_session(app)

    def boom() -> None:
        raise RuntimeError(HEADER_SECRET)

    app.add_api_route("/tools/boom", boom)
    client = TestClient(app, client=("127.0.0.1", 5000), raise_server_exceptions=False)
    for path, status in (("/static/nope", 404), ("/tools/boom", 500)):
        response = client.get(path)
        assert response.status_code == status
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "same-origin"
        assert response.headers["cache-control"] == "no-store"
        assert HEADER_SECRET not in response.text


def test_web_off_means_zero_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_ENABLED", "false")
    app = create_app(Settings())  # type: ignore[call-arg]
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not [
        p
        for p in paths
        if p == "/" or p.startswith(("/mcp", "/tools", "/settings", "/history", "/static"))
    ]
    client = TestClient(app, client=("127.0.0.1", 5000))
    for path in PAGES + ("/static/app.css",):
        assert client.get(path).status_code == 404
