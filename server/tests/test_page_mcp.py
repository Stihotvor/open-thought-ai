"""The MCP server pages with an in-memory store. The SQL is tested against Postgres
(integration/test_mcp_servers_pg.py), the whole flow in integration/e2e/test_mcp_admin_e2e.py."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import configure, load_settings, make_client

from ota_server.db.mcp_servers import AllowedTool, ManagedServer, ServerFields
from ota_server.db.settings import DbSettings
from ota_server.main import create_app
from ota_server.mcp.discover import DiscoverError
from ota_server.mcp.managed import managed_configs
from ota_server.mcp.port import RawTool
from ota_server.mcp.toolfilter import tool_hash
from ota_server.web import mcp_support, page_data, page_mcp, page_mcp_server, writes
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_deps import require_session
from ota_server.web.auth_sessions import Session

ORIGIN = {"Origin": "http://testserver"}
SETTINGS = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
ID = "11111111-1111-1111-1111-111111111111"
PAGE = f"/mcp/servers/{ID}"
URL = "https://203.0.114.7/webhook/s3cret-path"  # a public literal: the check needs no DNS
FORM = {"name": "n8n", "transport": "http", "url": URL, "timeout_s": "10", "headers": ""}
ASK = RawTool("ask", "asks <b>you</b>", {"type": "object"})


class Store:
    """The functions of db/mcp_servers.py over a list, and the audit rows. No rollback: a
    refused write must not reach the store at all."""

    def __init__(self) -> None:
        self.servers: list[ManagedServer] = []
        self.audit: list[tuple[str, dict[str, Any]]] = []
        self.down = False

    # the connection
    def execute(self, statement: Any, params: Any = None) -> None:
        if "INSERT INTO admin_audit" in str(statement):
            self.audit.append((params["event"], json.loads(params["detail"])))

    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...

    # the repository
    def read_servers(self, _conn: Any) -> list[ManagedServer]:
        return list(self.servers)

    def add_server(self, _conn: Any, name: str, fields: ServerFields) -> str:
        self.servers.append(ManagedServer(ID, name, fields))
        return ID

    def _put(self, server_id: str, **changes: Any) -> bool:
        found = [s for s in self.servers if s.id == server_id]
        self.servers = [replace(s, **changes) if s in found else s for s in self.servers]
        return bool(found)

    def update_server(self, _conn: Any, server_id: str, fields: ServerFields) -> bool:
        return self._put(server_id, fields=fields)

    def set_enabled(self, _conn: Any, server_id: str, enabled: bool) -> bool:
        return self._put(server_id, enabled=enabled)

    def save_tools(self, _conn: Any, server_id: str, tools: Any) -> None:
        self._put(server_id, tools=tuple(tools))

    def delete_server(self, _conn: Any, server_id: str) -> bool:
        before = len(self.servers)
        self.servers = [s for s in self.servers if s.id != server_id]
        return len(self.servers) < before


class Env:
    def __init__(self, app: FastAPI, client: TestClient, store: Store) -> None:
        self.app, self.client, self.store = app, client, store
        self.listed: list[RawTool] | str = [ASK]
        self.log_in()

    def log_in(self, ago: float = 0.0) -> None:
        """A session whose last password check was `ago` seconds ago."""
        session = Session("sid", "test-csrf", 0.0, 0.0, self.app.state.auth.clock() - ago)

        def current(request: Request) -> Session:
            request.state.session = session
            return session

        self.app.dependency_overrides[require_session] = current

    def post(self, path: str, data: Any = None, **fields: Any) -> Any:
        return self.client.post(
            path, data={"csrf": "test-csrf", **(data or {}), **fields}, headers=ORIGIN
        )

    def add(self, **fields: str) -> Any:
        return self.post("/mcp/servers", FORM, **fields)

    def get(self, path: str) -> str:
        response = self.client.get(path)
        assert response.status_code == 200, response.text
        return str(response.text)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Env:
    configure(monkeypatch, tmp_path)
    store = Store()
    monkeypatch.setattr(writes, "db_settings", lambda: SETTINGS)
    monkeypatch.setattr(writes, "open_write", lambda _s: store)
    monkeypatch.setattr(mcp_support, "read_servers", store.read_servers)
    monkeypatch.setattr(page_mcp, "add_server", store.add_server)
    for name in ("update_server", "set_enabled", "save_tools", "delete_server"):
        monkeypatch.setattr(page_mcp_server, name, getattr(store, name))
    servers_file = tmp_path / "servers.json"
    entry = {"name": "home", "transport": "http", "url": "https://home.example", "tools": {}}
    servers_file.write_text(json.dumps([{**entry, "headers": {"X": "MCP_SECRET_HOME"}}]))
    monkeypatch.setenv("OTA_MCP_SERVERS_FILE", str(servers_file))
    app = create_app(load_settings())
    app.state.auth.audit = AuditWriter(lambda _s: store, SETTINGS)  # type: ignore[arg-type,return-value]
    app.dependency_overrides[page_data.db_settings] = lambda: SETTINGS

    @contextmanager
    def opener(_settings: DbSettings) -> Iterator[None]:
        if store.down:
            raise HTTPException(status_code=503)
        yield None

    app.dependency_overrides[page_data.conn_factory] = lambda: opener
    env = Env(app, make_client(app), store)

    async def discover(_config: Any, _policy: Any) -> list[RawTool]:
        if isinstance(env.listed, str):
            raise DiscoverError(env.listed)
        return env.listed

    app.dependency_overrides[page_mcp_server.discoverer] = lambda: discover
    return env


# ---- add ----


def test_add_a_server(env: Env) -> None:
    response = env.add(headers="Authorization: MCP_SECRET_N8N")
    assert (response.status_code, response.headers["location"]) == (303, PAGE)
    [saved] = env.store.servers
    assert saved.fields == ServerFields("http", URL, {"Authorization": "MCP_SECRET_N8N"}, 10)
    assert env.store.audit == [("mcp_server_added", {"server": "n8n"})]
    body = env.get("/mcp")
    assert "n8n" in body and "home" in body and "servers file" in body
    assert "Restart needed" in body
    page = env.get(PAGE)
    assert "MCP_SECRET_N8N is not set on the server" in page
    assert "No tool is allowed yet" in page
    for shown in (body, page):
        assert "s3cret-path" not in shown


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"name": "home"}, "duplicate name"),
        ({"name": "device"}, "reserved"),
        ({"name": "a__b"}, "must not contain"),
        ({"name": ""}, "name must match"),
        ({"url": "ftp://203.0.114.7/x"}, "http"),
        ({"url": "https://10.0.0.1/x"}, "the address is not allowed: blocked address (private)"),
        ({"url": "https://169.254.169.254/x"}, "the address is not allowed"),
        ({"url": "http://203.0.114.7/x"}, "https"),
        ({"headers": "X: MCP_SECRET_HOME"}, "already used by"),
        ({"headers": "X: hunter2"}, "must name an MCP_SECRET_"),
        ({"timeout_s": "90"}, "timeout must be 1 to 60"),
        ({"transport": "stdio"}, "transport must be http or sse"),
    ],
)
def test_add_refuses(env: Env, fields: dict[str, str], message: str) -> None:
    response = env.add(**fields)
    assert response.status_code == 422
    assert message in response.text.replace("&#39;", "'")
    assert "hunter2" not in response.text
    assert env.store.servers == [] and env.store.audit == []


def test_a_name_or_a_secret_of_another_saved_server_is_refused(env: Env) -> None:
    env.add(headers="X: MCP_SECRET_A")
    assert "duplicate name" in env.add().text
    assert "already used by" in env.add(name="two", headers="X: MCP_SECRET_A").text
    assert len(env.store.servers) == 1


def test_every_write_needs_csrf_and_the_password(env: Env) -> None:
    env.add()
    before = list(env.store.servers)
    paths = [
        "/mcp/servers",
        PAGE,
        *(f"{PAGE}/{p}" for p in ("enabled", "delete", "check", "tools")),
    ]
    for path in paths:
        assert env.client.post(path, data=FORM, headers=ORIGIN).status_code == 403, path
    env.log_in(ago=301)
    for path in paths:
        response = env.post(path, FORM, enabled="off")
        target = "%2Fmcp" if path == "/mcp/servers" else PAGE.replace("/", "%2F")
        assert response.headers["location"] == f"/reauth?next={target}", path
    assert env.store.servers == before
    for page in ("/mcp", PAGE):  # no form that would lose its input
        body = env.get(page)
        assert "Enter the admin password again" in body
        assert body.count("<form") == 1  # log out


# ---- change, turn off, remove ----


def test_change_a_server(env: Env) -> None:
    env.add()
    env.store.save_tools(None, ID, [AllowedTool("ask", tool_hash(ASK))])
    env.store.audit.clear()
    assert env.post(PAGE, FORM, url="", timeout_s="20").status_code == 303
    [saved] = env.store.servers
    assert (saved.fields.url, saved.fields.timeout_s, len(saved.tools)) == (URL, 20, 1)
    env.post(PAGE, FORM, url="https://203.0.114.8/x", timeout_s="20")
    [saved] = env.store.servers
    assert saved.tools == ()  # they were seen on the old address
    assert env.store.audit == [
        ("mcp_server_changed", {"server": "n8n", "keys": "timeout_s"}),
        ("mcp_server_changed", {"server": "n8n", "keys": "url"}),
    ]


def test_a_save_without_a_change_writes_nothing(env: Env) -> None:
    env.add()
    env.store.audit.clear()
    assert env.post(PAGE, FORM, url="").status_code == 303
    assert env.store.audit == []


def test_a_bad_change_keeps_the_server(env: Env) -> None:
    env.add()
    before = list(env.store.servers)
    assert "not allowed" in env.post(PAGE, FORM, url="https://127.0.0.1/x").text
    response = env.post(PAGE, FORM, headers="X: MCP_SECRET_HOME")
    assert response.status_code == 422 and "already used by" in response.text
    assert env.store.servers == before


def test_turn_off_and_on(env: Env) -> None:
    env.add()
    assert env.post(f"{PAGE}/enabled", enabled="off").status_code == 303
    assert "<td>off</td>" in env.get("/mcp")
    assert "Restart needed" not in env.get("/mcp")  # it never ran
    assert env.post(f"{PAGE}/enabled", enabled="on").status_code == 303
    assert env.store.servers[0].enabled
    assert env.post(f"{PAGE}/enabled", enabled="maybe").status_code == 422


def test_remove(env: Env) -> None:
    env.add()
    env.app.state.mcp_managed = managed_configs(env.store.servers, [])
    assert "Restart needed" not in env.get("/mcp")
    assert env.post(f"{PAGE}/delete").headers["location"] == "/mcp"
    assert env.store.servers == []
    assert "Restart needed" in env.get("/mcp")  # it still runs
    assert env.client.get(PAGE).status_code == 404
    assert env.post(f"{PAGE}/delete").status_code == 404


# ---- tools ----


def test_check_and_allow_a_tool(env: Env) -> None:
    env.add()
    body = env.post(f"{PAGE}/check").text
    pin = tool_hash(ASK)
    assert f'value="ask:{pin}"' in body and "checked" not in body
    assert "asks &lt;b&gt;you&lt;/b&gt;" in body
    assert not env.store.servers[0].tools  # a check allows nothing
    response = env.post(f"{PAGE}/tools", allow=f"ask:{pin}", no_confirm="ask")
    assert response.status_code == 303
    assert env.store.servers[0].tools == (AllowedTool("ask", pin, confirm=False),)
    assert env.store.audit[-1] == ("mcp_tools_changed", {"server": "n8n", "tools": "ask!"})
    assert "runs without asking" in env.get(PAGE)
    assert env.post(f"{PAGE}/check").text.count(" checked") == 2
    env.listed = [RawTool("other", "", {})]
    assert "not offered now: ask" in env.post(f"{PAGE}/check").text


def test_the_tools_form_holds_a_hundred_tools(env: Env) -> None:
    env.add()
    names = [f"{i:03}" + "x" * 50 for i in range(100)]
    allow = [f"{name}:{tool_hash(ASK)}" for name in names]
    assert env.post(f"{PAGE}/tools", allow=allow, no_confirm=names).status_code == 303
    assert len(env.store.servers[0].tools) == 100
    assert env.add(headers="x" * 5000).status_code == 413  # the other forms keep the small limit


def test_a_failed_check_and_a_bad_tool_form(env: Env) -> None:
    env.add()
    env.listed = "no answer within 5 seconds"
    assert "no answer within 5 seconds" in env.post(f"{PAGE}/check").text
    env.listed = []
    assert "offers no tools" in env.post(f"{PAGE}/check").text
    assert env.post(f"{PAGE}/tools", allow="ask:nope").status_code == 422
    assert env.store.servers[0].tools == ()


# ---- faults ----


def test_without_the_database_the_file_still_shows(env: Env) -> None:
    env.store.down = True
    body = env.get("/mcp")
    assert "home" in body and "The database is not available" in body
    assert "Restart needed" not in body
    assert env.client.get(PAGE).status_code == 503


def test_a_server_that_clashes_with_the_file_shows_why(env: Env) -> None:
    env.store.servers = [ManagedServer(ID, "home", ServerFields("http", URL, {}, 10))]
    assert "not used: duplicate name" in env.get("/mcp")
