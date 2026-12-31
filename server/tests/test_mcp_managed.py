"""Managed MCP servers without a database: configs, startup load, tool discovery, form parsing."""

import logging
from typing import Any

import pytest
from mcp_fakes import AlwaysRedirectServer, FakeServer
from mcp_qa_support import run
from pydantic import SecretStr
from starlette.datastructures import FormData

from ota_server.db import mcp_servers
from ota_server.db.mcp_servers import AllowedTool, ManagedServer, ServerFields
from ota_server.db.settings import DbSettings
from ota_server.mcp import managed, registry
from ota_server.mcp.config import McpServerConfig
from ota_server.mcp.discover import DiscoverError, discover_tools
from ota_server.mcp.policy import SafeConnectionPolicy
from ota_server.mcp.port import RawTool
from ota_server.mcp.toolfilter import tool_hash
from ota_server.web.forms_mcp import McpFormError, parse_server, parse_tools, submitted
from ota_server.web.views_mcp import address, build_offered

PIN = "sha256:" + "a" * 64
URL = "https://n8n.example.com/path"
FIELDS = ServerFields("http", URL, {"Authorization": "MCP_SECRET_A"}, 7)


def server(name: str = "web", **extra: Any) -> ManagedServer:
    return ManagedServer("id-" + name, name, FIELDS, **extra)


# ---- configs ----


def test_a_managed_server_becomes_a_config() -> None:
    tools = (AllowedTool("ask", PIN), AllowedTool("peek", PIN, confirm=False))
    [config] = managed.managed_configs([server(tools=tools)], [])
    assert config == McpServerConfig(
        "web",
        "http",
        url=URL,
        timeout=7.0,
        tools={"ask": PIN, "peek": PIN},
        headers={"Authorization": "MCP_SECRET_A"},
        no_confirm=["peek"],
    )


def test_a_server_that_is_off_or_clashes_is_left_out(caplog: pytest.LogCaptureFixture) -> None:
    from_file = [McpServerConfig("home", "http", url=URL)]
    kept = managed.managed_configs(
        [server("home"), server("off", enabled=False), server("one"), server("two")], from_file
    )
    assert [c.name for c in kept] == ["one"]  # two uses the secret of one
    assert "duplicate name" in caplog.text and "already used by 'one'" in caplog.text
    assert URL not in caplog.text


def test_a_database_fault_at_startup_gives_no_managed_servers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(_settings: DbSettings) -> Any:
        raise RuntimeError("secret text")

    settings = DbSettings(device_id="t", database_url=SecretStr("postgresql://u:p@h/d"))
    with caplog.at_level(logging.ERROR):
        assert managed.load_managed(settings, [], connect=broken) == []
    assert "not loaded (RuntimeError)" in caplog.text and "secret text" not in caplog.text


def test_a_server_row_cannot_hold_a_transport_of_the_file_only() -> None:
    assert "stdio" not in mcp_servers.TRANSPORT_TO_DB


# ---- discovery ----


@pytest.mark.parametrize("transport", ["http", "sse"])
def test_discover_lists_the_tools(transport: str) -> None:
    async def scenario() -> list[str]:
        fake = FakeServer(transport)
        await fake.start()
        try:
            policy = SafeConnectionPolicy(frozenset({"127.0.0.1"}), environ=dict)
            return [t.name for t in await discover_tools(fake.config(), policy)]
        finally:
            await fake.stop()

    assert run(scenario()) == ["echo", "hidden"]


ANY_HOST = SafeConnectionPolicy(frozenset({"127.0.0.1"}), environ=dict)


def refused(config: McpServerConfig, policy: Any = ANY_HOST, **extra: Any) -> str:
    with pytest.raises(DiscoverError) as caught:
        run(discover_tools(config, policy, **extra))
    return str(caught.value)


def test_discover_refuses_a_private_address_and_a_missing_secret() -> None:
    policy = SafeConnectionPolicy(frozenset(), environ=dict)
    assert "blocked address" in refused(McpServerConfig("a", "http", "https://10.0.0.1/x"), policy)
    allowed = SafeConnectionPolicy(frozenset({"10.0.0.1"}), environ=dict)
    config = McpServerConfig("a", "http", "https://10.0.0.1/x", headers={"X": "MCP_SECRET_GONE"})
    assert "missing variable MCP_SECRET_GONE" in refused(config, allowed)


def test_discover_connects_only_to_the_checked_address() -> None:
    """DNS rebinding: the name passes the check, then points into the LAN."""
    answers = [["203.0.114.7"], ["10.0.0.1"]]

    async def resolver(_host: str) -> list[str]:
        return answers.pop(0)

    policy = SafeConnectionPolicy(frozenset(), resolver=resolver, environ=dict)
    config = McpServerConfig("a", "http", "https://rebind.example/x")
    assert "blocked address (private)" in refused(config, policy)
    assert answers == []


def test_discover_refuses_a_redirect() -> None:
    async def scenario() -> None:
        async with AlwaysRedirectServer() as fake:
            await discover_tools(fake.config("http"), ANY_HOST)

    with pytest.raises(DiscoverError, match="redirect"):
        run(scenario())


class SlowConnection:
    closed = False

    async def list_tools(self) -> list[RawTool]:
        import asyncio

        await asyncio.sleep(30)
        return []

    async def close(self) -> None:
        self.closed = True


def test_discover_gives_up_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CONNECT_TIMEOUT", 0.05)
    conn = SlowConnection()

    async def connect(_config: Any, _policy: Any) -> Any:
        return conn

    assert "no answer" in refused(McpServerConfig("a", "http", URL), connect=connect)
    assert conn.closed


def test_discover_never_shows_the_text_of_the_server() -> None:
    async def connect(_config: Any, _policy: Any) -> Any:
        raise RuntimeError("<b>from the server</b>")

    message = refused(McpServerConfig("a", "http", URL), connect=connect)
    assert message == "cannot list the tools (RuntimeError)"


# ---- forms ----

GOOD = {"transport": "sse", "url": f" {URL} ", "timeout_s": "5", "headers": ""}


def form(**extra: str) -> FormData:
    return FormData({**GOOD, **extra})


def test_parse_server() -> None:
    parsed = parse_server(form(headers="Authorization: MCP_SECRET_A\r\n\r\nX-Key:MCP_SECRET_B\r\n"))
    headers = {"Authorization": "MCP_SECRET_A", "X-Key": "MCP_SECRET_B"}
    assert parsed == ServerFields("sse", URL, headers, 5)
    assert parse_server(form(url=""), "https://old.example").url == "https://old.example"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("transport", "stdio", "transport"),
        ("url", "", "url"),
        ("url", "https://a b", "url"),
        ("url", "https://a/" + "x" * 1000, "url"),
        ("timeout_s", "0", "timeout"),
        ("timeout_s", "61", "timeout"),
        ("timeout_s", "1.5", "timeout"),
        ("headers", "no colon", "header"),
        ("headers", "Bad Name: MCP_SECRET_A", "header"),
        ("headers", "X: MCP_SECRET_A\nx: MCP_SECRET_B", "twice"),
        ("headers", "\n".join(f"X-{i}: MCP_SECRET_{i}" for i in range(11)), "at most 10"),
    ],
)
def test_parse_server_refuses(field: str, value: str, message: str) -> None:
    with pytest.raises(McpFormError, match=message):
        parse_server(form(**{field: value}))


def test_a_pasted_secret_is_not_shown_again() -> None:
    assert "headers" not in submitted(form(headers="Authorization: Bearer abc123"))
    assert "headers" not in submitted(form(headers="abc123"))
    kept = "Authorization: MCP_SECRET_A"
    assert submitted(form(headers=kept))["headers"] == kept


def test_parse_tools() -> None:
    ticked = FormData(
        [("allow", f"a:{PIN}"), ("allow", f"b:{PIN}"), ("no_confirm", "b"), ("no_confirm", "c")]
    )
    assert parse_tools(ticked) == (AllowedTool("a", PIN), AllowedTool("b", PIN, confirm=False))
    assert parse_tools(FormData()) == ()
    for bad in ("a", "a:sha256:1", f"a b:{PIN}"):
        with pytest.raises(McpFormError):
            parse_tools(FormData([("allow", bad)]))
    with pytest.raises(McpFormError, match="at most 100"):
        parse_tools(FormData([("allow", f"t{i}:{PIN}") for i in range(101)]))


# ---- views ----


def test_offered_tools_show_what_changed_and_what_cannot_be_allowed() -> None:
    same, changed = RawTool("same", "d", {}), RawTool("changed", "new text", {})
    listed = [
        same,
        changed,
        RawTool("fresh", "d", {}),
        RawTool("bad name", "d", {}),
        RawTool("wordy", "d" * 1001, {}),
        RawTool("deep", "d", {"x": "y" * 4000}),
        RawTool("same", "a second tool with the same name", {}),
    ]
    allowed = (
        AllowedTool("same", tool_hash(same), confirm=False),
        AllowedTool("changed", PIN, confirm=False),
    )
    views = {view.name: view for view in build_offered(server(tools=allowed), listed)}
    assert (views["same"].state, views["same"].confirm) == ("allowed", False)
    assert (views["changed"].state, views["changed"].confirm) == (
        "changed since you allowed it",
        True,
    )
    assert views["fresh"].state == "new" and views["fresh"].problem == ""
    assert "characters" in views["bad name"].problem
    assert "description" in views["wordy"].problem and "schema" in views["deep"].problem
    many = [RawTool(f"t{i}", "", {}) for i in range(120)]
    assert [v.name for v in build_offered(server(), many)] == [f"t{i}" for i in range(100)]


def test_address_hides_the_path() -> None:
    assert address("https://h.example:8443/webhook/s3cret") == "https://h.example:8443/…"
    assert address("https://h.example") == "https://h.example"
