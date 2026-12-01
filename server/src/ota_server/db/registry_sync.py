"""sync_registry(settings, servers): write the live MCP registry into `mcp_server` and `tool`.

The app role has DML only. One direct connection, one transaction. The sync never writes
`enabled` or `confirm` of a server, never writes a URL or a header (a URL can hold a secret),
and never deletes a row: a tool that is no longer listed keeps its old `seen_at` and the pages
show it as stale. A changed `schema_hash` switches the tool off and clears `approved_at`
(docs/data-model.md). Logs the class name of an error only.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, text

from ota_server.db.engine import connect as _connect
from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

DEVICE = "device"  # the seeded built-in server: never touched here
TRANSPORT_MAP = {"http": "streamable_http", "sse": "sse", "stdio": "stdio"}

# url '' because the device CHECK needs a non-NULL url for every other transport.
SERVER_SQL = (
    "INSERT INTO mcp_server (name, transport, url) VALUES (:name, :transport, '') "
    "ON CONFLICT (name) DO UPDATE SET transport = EXCLUDED.transport RETURNING id"
)
TOOL_SQL = (
    "INSERT INTO tool (mcp_server_id, name, schema_hash) "
    "VALUES (CAST(:server AS uuid), :name, :hash) "
    "ON CONFLICT (mcp_server_id, name) DO UPDATE SET seen_at = now(), "
    "enabled = tool.enabled AND tool.schema_hash = EXCLUDED.schema_hash, "
    "approved_at = CASE WHEN tool.schema_hash = EXCLUDED.schema_hash "
    "THEN tool.approved_at END, "
    "schema_hash = EXCLUDED.schema_hash"
)

Connect = Callable[[DbSettings], Connection]


@dataclass(frozen=True)
class ToolRecord:
    name: str  # the bare tool name
    schema_hash: str


@dataclass(frozen=True)
class ServerRecord:
    name: str
    transport: str  # as in the servers file: http, sse or stdio
    tools: tuple[ToolRecord, ...]


def sync_registry(
    settings: DbSettings, servers: Sequence[ServerRecord], *, connect: Connect = _connect
) -> int:
    """Upsert the servers and their tools. Returns the number of tools written."""
    written = 0
    connection = connect(settings)
    try:
        for server in servers:
            if server.name == DEVICE:
                continue
            transport = TRANSPORT_MAP[server.transport]
            row = connection.execute(
                text(SERVER_SQL), {"name": server.name, "transport": transport}
            )
            server_id = str(row.scalar_one())
            for tool in server.tools:
                params = {"server": server_id, "name": tool.name, "hash": tool.schema_hash}
                connection.execute(text(TOOL_SQL), params)
                written += 1
        connection.commit()
    finally:
        connection.close()
    return written
