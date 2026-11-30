"""Secret-free models of the live state: status, MCP servers, tools (decision rules 9, 11, 12)."""

from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Protocol

from ..hub.types import ToolSpec
from ..mcp.config import McpServerConfig


class LiveSource(Protocol):
    name: str

    def specs(self) -> Sequence[ToolSpec]: ...


DB_OK = "ok"
DB_UNAVAILABLE = "unavailable"
DB_NOT_CONFIGURED = "not configured"
CONNECTED = "connected"
NOT_CONNECTED = "not connected"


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


def build_status(
    pipeline: str, database: str, configs: Sequence[McpServerConfig], sources: Sequence[LiveSource]
) -> StatusView:
    tools = sum(len(source.specs()) for source in sources)
    return StatusView(pipeline, database, len(configs), len(sources), tools, package_version())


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


@dataclass(frozen=True)
class ToolView:
    full_name: str
    description: str
    confirm: bool


def build_tools(sources: Sequence[LiveSource]) -> tuple[ToolView, ...]:
    return tuple(
        ToolView(spec.full_name, spec.description, spec.confirm)
        for source in sources
        for spec in source.specs()
    )
