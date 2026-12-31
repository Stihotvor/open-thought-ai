"""The MCP servers that the admin manages on the web page, in `mcp_server` and `tool`.

A managed row has a non-empty url. The rows of the servers file have url '' (registry_sync.py)
and are not touched here, except that a new managed server may take over a leftover row of the
same name. An allowed tool is a `tool` row with enabled = true; schema_hash is its pin.
The caller owns the transaction. No value reaches a log.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

TRANSPORT_TO_DB = {"http": "streamable_http", "sse": "sse"}
TRANSPORT_FROM_DB = {stored: name for name, stored in TRANSPORT_TO_DB.items()}

MANAGED = "transport IN ('streamable_http', 'sse') AND url <> ''"
SERVERS_SQL = (
    "SELECT id, name, transport, url, secret_headers, timeout_s, enabled "  # nosec B608
    f"FROM mcp_server WHERE {MANAGED} ORDER BY created_at, name"
)
TOOLS_SQL = (
    "SELECT mcp_server_id, name, schema_hash, confirm FROM tool "
    "WHERE enabled ORDER BY mcp_server_id, name"
)
INSERT_SQL = (
    "INSERT INTO mcp_server (name, transport, url, secret_headers, timeout_s) "
    "VALUES (:name, :transport, :url, CAST(:headers AS jsonb), :timeout_s) "
    "ON CONFLICT (name) DO UPDATE SET transport = EXCLUDED.transport, url = EXCLUDED.url, "
    "secret_headers = EXCLUDED.secret_headers, timeout_s = EXCLUDED.timeout_s, enabled = true, "
    "created_at = now() WHERE mcp_server.url = '' RETURNING id"
)
UPDATE_SQL = (
    "UPDATE mcp_server SET transport = :transport, url = :url, "  # nosec B608
    "secret_headers = CAST(:headers AS jsonb), timeout_s = :timeout_s "
    f"WHERE id = CAST(:id AS uuid) AND {MANAGED}"
)
ENABLE_SQL = (
    "UPDATE mcp_server SET enabled = :enabled "  # nosec B608
    f"WHERE id = CAST(:id AS uuid) AND {MANAGED}"
)
DELETE_SQL = f"DELETE FROM mcp_server WHERE id = CAST(:id AS uuid) AND {MANAGED}"  # nosec B608
CLEAR_TOOLS_SQL = "DELETE FROM tool WHERE mcp_server_id = CAST(:id AS uuid)"
ALLOW_TOOL_SQL = (
    "INSERT INTO tool (mcp_server_id, name, schema_hash, enabled, confirm, approved_at) "
    "VALUES (CAST(:id AS uuid), :name, :pin, true, :confirm, now())"
)


@dataclass(frozen=True)
class AllowedTool:
    name: str  # the bare tool name
    pin: str  # "sha256:<64 hex>" of what the admin saw
    confirm: bool = True


@dataclass(frozen=True)
class ServerFields:
    """What the admin can change on a saved server."""

    transport: str  # http or sse, as in the servers file
    url: str
    headers: Mapping[str, str]  # header name to MCP_SECRET_* name, never a secret
    timeout_s: int


@dataclass(frozen=True)
class ManagedServer:
    id: str
    name: str
    fields: ServerFields
    enabled: bool = True
    tools: tuple[AllowedTool, ...] = ()


def read_servers(conn: Connection) -> list[ManagedServer]:
    """All managed servers with their allowed tools."""
    tools: dict[str, list[AllowedTool]] = {}
    for row in conn.execute(text(TOOLS_SQL)).mappings():
        tool = AllowedTool(row["name"], row["schema_hash"], row["confirm"])
        tools.setdefault(str(row["mcp_server_id"]), []).append(tool)
    return [
        _server(row, tuple(tools.get(str(row["id"]), ())))
        for row in conn.execute(text(SERVERS_SQL)).mappings()
    ]


def _server(row: Mapping[Any, Any], tools: tuple[AllowedTool, ...]) -> ManagedServer:
    fields = ServerFields(
        TRANSPORT_FROM_DB[row["transport"]], row["url"], row["secret_headers"], row["timeout_s"]
    )
    return ManagedServer(str(row["id"]), row["name"], fields, row["enabled"], tools)


def _params(fields: ServerFields) -> dict[str, str | int]:
    return {
        "transport": TRANSPORT_TO_DB[fields.transport],
        "url": fields.url,
        "headers": json.dumps(dict(fields.headers)),
        "timeout_s": fields.timeout_s,
    }


def add_server(conn: Connection, name: str, fields: ServerFields) -> str | None:
    """Insert a server with no allowed tools. Returns its id, or None when the name is taken."""
    server_id = conn.execute(text(INSERT_SQL), {"name": name, **_params(fields)}).scalar()
    if server_id is None:
        return None
    save_tools(conn, str(server_id), ())  # a leftover row can still have tools
    return str(server_id)


def update_server(conn: Connection, server_id: str, fields: ServerFields) -> bool:
    return conn.execute(text(UPDATE_SQL), {"id": server_id, **_params(fields)}).rowcount == 1


def set_enabled(conn: Connection, server_id: str, enabled: bool) -> bool:
    return conn.execute(text(ENABLE_SQL), {"id": server_id, "enabled": enabled}).rowcount == 1


def delete_server(conn: Connection, server_id: str) -> bool:
    """Delete the server; its tools go by cascade."""
    return conn.execute(text(DELETE_SQL), {"id": server_id}).rowcount == 1


def save_tools(conn: Connection, server_id: str, tools: Sequence[AllowedTool]) -> None:
    """Replace the allowed tools of a server."""
    conn.execute(text(CLEAR_TOOLS_SQL), {"id": server_id})
    for tool in tools:
        params = {"id": server_id, "name": tool.name, "pin": tool.pin, "confirm": tool.confirm}
        conn.execute(text(ALLOW_TOOL_SQL), params)
