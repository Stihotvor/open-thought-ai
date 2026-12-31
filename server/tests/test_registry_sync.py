"""Registry sync: the SQL calls, the transport map, the records and the loop. No database."""

import asyncio
from typing import Any

import pytest
from pydantic import SecretStr

from ota_server import registry_sync_loop as loop_module
from ota_server.db import registry_sync
from ota_server.db.registry_sync import ServerRecord, ToolRecord, sync_registry
from ota_server.db.settings import DbSettings
from ota_server.hub.types import ToolSpec
from ota_server.mcp.config import McpServerConfig

SETTINGS = DbSettings(device_id="dev1", database_url=SecretStr("postgresql+psycopg://u:p@h/d"))


class FakeResult:
    def scalar_one_or_none(self) -> str:
        return "00000000-0000-0000-0000-000000000001"


class FakeConn:
    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail_on = fail_on
        self.committed = False
        self.closed = False

    def execute(self, statement: Any, params: Any = None) -> FakeResult:
        sql = str(statement)
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("boom")
        self.calls.append((sql, params))
        return FakeResult()

    def commit(self) -> None:
        self.committed = True

    def close(self) -> None:
        self.closed = True


def run(servers: list[ServerRecord], conn: FakeConn) -> int:
    return sync_registry(SETTINGS, servers, connect=lambda s: conn)  # type: ignore[arg-type,return-value]


def test_transport_map_and_tool_rows() -> None:
    conn = FakeConn()
    servers = [
        ServerRecord("web", "http", (ToolRecord("a", "sha256:1"), ToolRecord("b", "sha256:2"))),
        ServerRecord("cli", "stdio", ()),
    ]
    assert run(servers, conn) == 2
    transports = [p["transport"] for sql, p in conn.calls if "INTO mcp_server" in sql]
    assert transports == ["streamable_http", "stdio"]
    assert [p["name"] for sql, p in conn.calls if "INTO tool" in sql] == ["a", "b"]
    assert conn.committed and conn.closed


def test_a_server_of_the_web_page_is_only_marked_as_seen() -> None:
    conn = FakeConn()
    assert run([ServerRecord("web", "http", (ToolRecord("a", "h"),), managed=True)], conn) == 1
    assert [sql for sql, _ in conn.calls] == [registry_sync.SEEN_SQL]


def test_device_server_is_skipped() -> None:
    conn = FakeConn()
    assert run([ServerRecord("device", "stdio", (ToolRecord("a", "h"),))], conn) == 0
    assert conn.calls == []


def test_sql_never_writes_enabled_of_a_server_or_a_url() -> None:
    assert "enabled" not in registry_sync.SERVER_SQL.split("DO UPDATE")[1]
    assert "url" not in registry_sync.SERVER_SQL.split("VALUES")[1].split("ON CONFLICT")[0].replace(
        "''", ""
    )


def test_error_closes_the_connection_and_does_not_commit() -> None:
    conn = FakeConn(fail_on="INTO tool")
    with pytest.raises(RuntimeError):
        run([ServerRecord("web", "http", (ToolRecord("a", "h"),))], conn)
    assert conn.closed and not conn.committed


class FakeSource:
    def __init__(self, name: str, specs: list[ToolSpec]) -> None:
        self.name = name
        self._specs = specs

    def specs(self) -> list[ToolSpec]:
        return self._specs


def config(name: str, transport: str = "http") -> McpServerConfig:
    return McpServerConfig(name, transport, None, None, (), {}, {})  # type: ignore[arg-type]


def test_build_records_hash_changes_with_the_schema() -> None:
    def spec(schema: dict[str, Any]) -> ToolSpec:
        return ToolSpec("web", "a", "desc", schema, True)

    first = loop_module.build_records([config("web")], [FakeSource("web", [spec({})])])
    second = loop_module.build_records([config("web")], [FakeSource("web", [spec({"x": 1})])])
    assert first[0].tools[0].schema_hash.startswith("sha256:")
    assert first[0].tools[0].schema_hash != second[0].tools[0].schema_hash


def test_build_records_server_not_live_has_no_tools() -> None:
    records = loop_module.build_records([config("gone", "sse")], [])
    assert records == [ServerRecord("gone", "sse", ())]


def test_build_records_marks_the_servers_of_the_web_page() -> None:
    records = loop_module.build_records([config("file"), config("page")], [], {"page"})
    assert [(r.name, r.managed) for r in records] == [("file", False), ("page", True)]


class Stop(BaseException):
    pass


def test_loop_logs_the_class_only_and_keeps_going(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    calls: list[int] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) > 2:
            raise Stop

    def fake(settings: DbSettings, servers: Any) -> int:
        calls.append(1)
        raise ValueError("secret text")

    monkeypatch.setattr(loop_module, "sync_registry", fake)
    with pytest.raises(Stop):
        asyncio.run(loop_module.registry_sync_loop(SETTINGS, lambda: [], sleep=sleep))
    assert sleeps == [10.0, 86400.0, 86400.0] and len(calls) == 2
