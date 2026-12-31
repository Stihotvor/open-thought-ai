"""Secret-free models of the MCP server pages. The path of a URL can hold a secret, so a page
shows the scheme and the host only."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..db.mcp_servers import ManagedServer
from ..hub.types import SEP, TOOL_NAME
from ..mcp.config import McpServerConfig
from ..mcp.managed import check_managed
from ..mcp.port import RawTool
from ..mcp.toolfilter import MAX_DESCRIPTION, MAX_SCHEMA, schema_json, tool_hash
from .forms_mcp import MAX_TOOLS
from .views_live import LiveSource, McpServerView, build_mcp_servers

ALLOWED = "allowed"
NEW = "new"
CHANGED = "changed since you allowed it"


def address(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    return f"{parts.scheme}://{host}/…" if parts.path.strip("/") else f"{parts.scheme}://{host}"


@dataclass(frozen=True)
class ManagedServerView:
    id: str
    enabled: bool
    problem: str  # why the server cannot be used, "" when it can
    row: McpServerView


def build_managed(
    servers: Sequence[ManagedServer],
    from_file: Sequence[McpServerConfig],
    sources: Sequence[LiveSource],
) -> tuple[ManagedServerView, ...]:
    views = []
    accepted = list(from_file)
    for server in servers:
        problem = ""
        fields = server.fields
        config = McpServerConfig(
            server.name, fields.transport, fields.url, headers=dict(fields.headers)
        )
        if server.enabled:
            try:
                accepted.append(check_managed(server, accepted))
            except ValueError as exc:
                problem = str(exc)
        [row] = build_mcp_servers([config], [] if problem else sources)
        views.append(ManagedServerView(server.id, server.enabled, problem, row))
    return tuple(views)


@dataclass(frozen=True)
class OfferedTool:
    name: str
    description: str
    schema: str
    pin: str
    state: str
    confirm: bool
    problem: str  # why the tool cannot be allowed, "" when it can


def _problem(server: str, tool: RawTool, schema: str) -> str:
    if not TOOL_NAME.fullmatch(f"{server}{SEP}{tool.name}"):
        return "the name is too long or has characters that are not allowed"
    if len(tool.description) > MAX_DESCRIPTION:
        return f"the description is longer than {MAX_DESCRIPTION} characters"
    if len(schema) > MAX_SCHEMA:
        return f"the input schema is longer than {MAX_SCHEMA} characters"
    return ""


def build_offered(server: ManagedServer, tools: Sequence[RawTool]) -> tuple[OfferedTool, ...]:
    """The listed tools, at most MAX_TOOLS, next to what the admin allowed before."""
    allowed = {tool.name: tool for tool in server.tools}
    first = {tool.name: tool for tool in reversed(tools)}  # a repeated name counts once
    offered = []
    for tool in list(reversed(first.values()))[:MAX_TOOLS]:
        schema, pin, old = schema_json(tool), tool_hash(tool), allowed.get(tool.name)
        same = old is not None and old.pin == pin
        problem = _problem(server.name, tool, schema)
        offered.append(
            OfferedTool(
                tool.name[:64] if problem else tool.name,
                tool.description[:MAX_DESCRIPTION],
                json.dumps(tool.schema, indent=2, ensure_ascii=False)[: 2 * MAX_SCHEMA],
                pin,
                ALLOWED if same else NEW if old is None else CHANGED,
                old.confirm if same and old is not None else True,
                problem,
            )
        )
    return tuple(offered)


def missing_variables(headers: Mapping[str, str], environ: Mapping[str, str]) -> tuple[str, ...]:
    """The MCP_SECRET_* names of a server that the server process does not have."""
    return tuple(name for name in headers.values() if not environ.get(name))
