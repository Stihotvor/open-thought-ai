"""Managed MCP servers (web page) as McpServerConfig, checked by the rules of the servers file.

The servers file wins: a managed server that clashes with it is skipped with a logged reason.
"""

import logging
from collections.abc import Callable, Iterable, Sequence

from sqlalchemy import Connection

from ota_server.db.engine import connect as _connect
from ota_server.db.mcp_servers import ManagedServer, ServerFields, read_servers
from ota_server.db.settings import DbSettings
from ota_server.mcp.config import McpServerConfig, check_entry

log = logging.getLogger(__name__)


def check_server(
    name: str, fields: ServerFields, others: Sequence[McpServerConfig]
) -> McpServerConfig:
    """The config without tools. Raises ValueError with a reason that is safe to show."""
    return check_managed(ManagedServer("", name, fields), others)


def check_managed(server: ManagedServer, others: Sequence[McpServerConfig]) -> McpServerConfig:
    entry = {
        "name": server.name,
        "transport": server.fields.transport,
        "url": server.fields.url,
        "headers": dict(server.fields.headers),
        "timeout": server.fields.timeout_s,
        "tools": {tool.name: tool.pin for tool in server.tools},
        "no_confirm": [tool.name for tool in server.tools if not tool.confirm],
    }
    return check_entry(entry, others)


def managed_configs(
    servers: Iterable[ManagedServer], from_file: Sequence[McpServerConfig]
) -> list[McpServerConfig]:
    """The configs of the servers that are on. A bad one is logged and skipped."""
    kept: list[McpServerConfig] = []
    for server in servers:
        if not server.enabled:
            continue
        try:
            kept.append(check_managed(server, [*from_file, *kept]))
        except ValueError as exc:
            log.error("mcp %s (web page) skipped: %s", server.name, exc)
    return kept


def load_managed(
    settings: DbSettings,
    from_file: Sequence[McpServerConfig],
    *,
    connect: Callable[[DbSettings], Connection] = _connect,
) -> list[McpServerConfig]:
    """Read the managed servers once at startup. A failure is logged and gives none."""
    if settings.database_url is None:
        return []
    try:
        with connect(settings) as conn:
            return managed_configs(read_servers(conn), from_file)
    except Exception as exc:
        log.error("mcp servers of the web page not loaded (%s)", type(exc).__name__)
        return []
