"""Secret-free models of the live state: status, MCP servers, tools (decision rules 9, 11, 12)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Protocol

from ..hub.types import SEP, ToolSpec
from ..mcp.config import McpServerConfig


class LiveSource(Protocol):
    name: str

    def specs(self) -> Sequence[ToolSpec]: ...


DB_OK = "ok"
DB_UNAVAILABLE = "unavailable"
DB_NOT_CONFIGURED = "not configured"
CONNECTED = "connected"
NOT_CONNECTED = "not connected"
MEMORY_OFF = "off"


def package_version() -> str:
    try:
        return version("ota-server")
    except PackageNotFoundError:
        return "unknown"


@dataclass(frozen=True)
class StatusView:
    pipeline: str
    database: str
    configured_servers: int
    live_servers: int
    tool_count: int
    version: str
    memory: str = MEMORY_OFF


def build_status(
    pipeline: str,
    database: str,
    configs: Sequence[McpServerConfig],
    sources: Sequence[LiveSource],
    memory: str = MEMORY_OFF,
) -> StatusView:
    tools = sum(len(source.specs()) for source in sources)
    return StatusView(
        pipeline, database, len(configs), len(sources), tools, package_version(), memory
    )


@dataclass(frozen=True)
class McpServerView:
    name: str
    transport: str
    state: str
    tool_count: int
    header_names: tuple[str, ...]
    secret_envs: tuple[str, ...]


def build_mcp_servers(
    configs: Sequence[McpServerConfig], sources: Sequence[LiveSource]
) -> tuple[McpServerView, ...]:
    """Header names and MCP_SECRET_* names only: no stdio env values, no args, no URL."""
    live = {source.name: source for source in sources}
    views = []
    for config in configs:
        source = live.get(config.name)
        count = len(source.specs()) if source is not None else 0
        state = CONNECTED if source is not None and count > 0 else NOT_CONNECTED
        views.append(
            McpServerView(
                config.name,
                config.transport,
                state,
                count,
                tuple(config.headers),
                tuple(config.headers.values()),
            )
        )
    return tuple(views)


LIVE = "live"
STALE = "stale"
NOT_LIVE = "not live"


@dataclass(frozen=True)
class ToolView:
    full_name: str
    description: str
    confirm: bool
    state: str = LIVE
    tool_id: str = ""


def build_tools(
    sources: Sequence[LiveSource], stored: Sequence[Mapping[str, Any]] = ()
) -> tuple[ToolView, ...]:
    """Live tools first. Stored tools that are not live follow, marked stale or not live."""
    live = tuple(
        ToolView(spec.full_name, spec.description, spec.confirm)
        for source in sources
        for spec in source.specs()
    )
    seen = {tool.full_name for tool in live}
    others = tuple(
        ToolView(
            f"{row['server']}{SEP}{row['name']}",
            "",
            bool(row["confirm"]),
            STALE if row["stale"] else NOT_LIVE,
            str(row["id"]) if row.get("id") is not None else "",
        )
        for row in stored
        if f"{row['server']}{SEP}{row['name']}" not in seen
    )
    return live + others
