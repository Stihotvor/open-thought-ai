"""The managed MCP servers as the app role against a real Postgres, next to the registry sync."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from ota_server.db.engine import connect
from ota_server.db.mcp_servers import (
    AllowedTool,
    ManagedServer,
    ServerFields,
    add_server,
    delete_server,
    read_servers,
    save_tools,
    set_enabled,
    update_server,
)
from ota_server.db.migrate import migrate
from ota_server.db.registry_sync import ServerRecord, ToolRecord, sync_registry
from ota_server.mcp.managed import load_managed

from .pg_support import AppInstance, owner_exec

PIN, NEW_PIN = "sha256:" + "a" * 64, "sha256:" + "b" * 64
FIELDS = ServerFields("http", "https://a.example/x", {"Authorization": "MCP_SECRET_A"}, 7)
ASK, PEEK = AllowedTool("ask", PIN), AllowedTool("peek", PIN, confirm=False)
EVENTS = ("mcp_server_added", "mcp_server_changed", "mcp_server_deleted", "mcp_tools_changed")


@pytest.fixture
def conn(app_instance: AppInstance) -> Iterator[Connection]:
    with connect(app_instance.app) as connection:
        yield connection


def added(conn: Connection, name: str = "web") -> str:
    server_id = add_server(conn, name, FIELDS)
    assert server_id is not None
    conn.commit()
    return server_id


def test_a_server_and_its_tools_round_trip(conn: Connection) -> None:
    server_id = added(conn)
    save_tools(conn, server_id, [PEEK, ASK])
    assert read_servers(conn) == [ManagedServer(server_id, "web", FIELDS, True, (ASK, PEEK))]
    changed = ServerFields("sse", "https://b.example", {}, 60)
    assert update_server(conn, server_id, changed) and set_enabled(conn, server_id, False)
    save_tools(conn, server_id, [ASK])
    assert read_servers(conn) == [ManagedServer(server_id, "web", changed, False, (ASK,))]
    assert delete_server(conn, server_id)
    assert read_servers(conn) == []
    assert conn.execute(text("SELECT count(*) FROM tool")).scalar_one() == 0
    assert not delete_server(conn, server_id)


def test_a_used_name_and_the_device_row_are_safe(conn: Connection) -> None:
    added(conn)
    assert add_server(conn, "web", FIELDS) is None
    assert add_server(conn, "device", FIELDS) is None
    device = conn.execute(text("SELECT id FROM mcp_server WHERE name = 'device'")).scalar_one()
    assert not update_server(conn, str(device), FIELDS)
    assert not set_enabled(conn, str(device), False)
    assert not delete_server(conn, str(device))


def test_a_new_server_takes_over_a_row_of_the_servers_file(
    app_instance: AppInstance, conn: Connection
) -> None:
    sync_registry(app_instance.app, [ServerRecord("web", "stdio", (ToolRecord("old", PIN),))])
    conn.execute(text("UPDATE tool SET enabled = true"))
    assert read_servers(conn) == []  # a row of the file is not managed
    server_id = added(conn)
    assert read_servers(conn) == [ManagedServer(server_id, "web", FIELDS)]


def test_the_sync_keeps_the_pins_of_a_managed_server(
    app_instance: AppInstance, conn: Connection
) -> None:
    """The admin allowed a new version of the tool; the server still runs the old one."""
    server_id = added(conn)
    save_tools(conn, server_id, [AllowedTool("ask", NEW_PIN)])
    conn.execute(text("UPDATE tool SET seen_at = now() - interval '40 days'"))
    conn.commit()
    live = (ToolRecord("ask", PIN), ToolRecord("not_allowed", PIN))
    sync_registry(app_instance.app, [ServerRecord("web", "http", live, managed=True)])
    [saved] = read_servers(conn)
    assert (saved.fields, saved.tools) == (FIELDS, (AllowedTool("ask", NEW_PIN),))
    fresh = "SELECT bool_and(seen_at > now() - interval '1 minute'), count(*) FROM tool"
    assert tuple(conn.execute(text(fresh)).one()) == (True, 1)
    # The same name in the servers file changes nothing either.
    sync_registry(app_instance.app, [ServerRecord("web", "stdio", live)])
    assert read_servers(conn) == [saved]


def test_the_sync_does_not_bring_back_a_removed_server(
    app_instance: AppInstance, conn: Connection
) -> None:
    delete_server(conn, added(conn))
    conn.commit()
    sync_registry(
        app_instance.app, [ServerRecord("web", "http", (ToolRecord("ask", PIN),), managed=True)]
    )
    names = conn.execute(text("SELECT name FROM mcp_server")).scalars().all()
    assert names == ["device"]


def test_load_managed_reads_the_servers_that_are_on(
    app_instance: AppInstance, conn: Connection
) -> None:
    server_id = added(conn)
    save_tools(conn, server_id, [ASK, PEEK])
    other = add_server(conn, "off", ServerFields("sse", "https://c.example", {}, 10))
    assert other is not None and set_enabled(conn, other, False)
    conn.commit()
    [config] = load_managed(app_instance.app, [])
    assert (config.name, config.timeout, config.no_confirm) == ("web", 7.0, ["peek"])


# ---- migration 0007 ----


def test_the_timeout_check(conn: Connection) -> None:
    with pytest.raises(IntegrityError, match="ck_mcp_server_timeout_s"):
        add_server(conn, "web", ServerFields("http", "https://a.example", {}, 61))


def test_new_audit_events_and_the_downgrade(app_instance: AppInstance) -> None:
    table = f"{app_instance.schema}.admin_audit"
    for event in EVENTS:
        owner_exec(app_instance, f"INSERT INTO {table} (event) VALUES ('{event}')")

    def downgrade() -> None:
        migrate(app_instance.owner, downgrade=True, allow_downgrade=True, downgrade_target="0006")

    with pytest.raises(DBAPIError, match="downgrade refused"):
        downgrade()
    owner_exec(app_instance, f"DELETE FROM {table}")
    downgrade()
    with pytest.raises(IntegrityError, match="ck_admin_audit_event"):
        owner_exec(app_instance, f"INSERT INTO {table} (event) VALUES ('{EVENTS[0]}')")
