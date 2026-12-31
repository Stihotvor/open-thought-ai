"""registry_sync_loop(settings, read_servers): sync the live MCP registry after a short delay,
then every 24 hours, so `tool.seen_at` stays fresh while the server runs (docs/data-model.md).

Logs the class name of an error only, never its message.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Container, Sequence

from ota_server.db.registry_sync import ServerRecord, ToolRecord, sync_registry
from ota_server.db.settings import DbSettings
from ota_server.hub.types import ToolSpec
from ota_server.mcp.config import McpServerConfig
from ota_server.mcp.port import RawTool
from ota_server.mcp.toolfilter import tool_hash

log = logging.getLogger(__name__)

FIRST_DELAY = 10.0
INTERVAL = 86400.0

Sleep = Callable[[float], Awaitable[object]]
ReadServers = Callable[[], Sequence[ServerRecord]]


def build_records(
    configs: Sequence[McpServerConfig],
    sources: Sequence[object],
    managed: Container[str] = (),
) -> list[ServerRecord]:
    """One record per configured server. A server that is not live has no tools.

    managed holds the names of the servers of the web page."""
    live = {getattr(source, "name", ""): source for source in sources}
    records = []
    for config in configs:
        source = live.get(config.name)
        specs: list[ToolSpec] = source.specs() if source is not None else []  # type: ignore[attr-defined]
        tools = tuple(
            ToolRecord(spec.name, tool_hash(RawTool(spec.name, spec.description, spec.schema)))
            for spec in specs
        )
        records.append(ServerRecord(config.name, config.transport, tools, config.name in managed))
    return records


async def registry_sync_loop(
    settings: DbSettings,
    read_servers: ReadServers,
    *,
    first_delay: float = FIRST_DELAY,
    interval: float = INTERVAL,
    sleep: Sleep = asyncio.sleep,
) -> None:
    """Run forever. Every Exception is logged by class name; cancellation passes through."""
    await sleep(first_delay)
    while True:
        try:
            written = await asyncio.to_thread(lambda: sync_registry(settings, read_servers()))
            log.info("registry sync: tools=%d", written)
        except Exception as exc:
            log.error("registry sync crashed (%s)", type(exc).__name__)
        await sleep(interval)
