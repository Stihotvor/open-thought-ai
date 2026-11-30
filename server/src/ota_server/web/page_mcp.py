"""The MCP servers page (decision rule 11). No connection is opened."""

from fastapi import APIRouter, Request
from starlette.responses import Response

from ..config import get_settings
from ..mcp.config import load_servers
from .views_live import build_mcp_servers

router = APIRouter()


@router.get("/mcp")
def mcp(request: Request) -> Response:
    configs = load_servers(get_settings().mcp_servers_file)
    sources = getattr(request.app.state, "mcp_sources", [])
    servers = build_mcp_servers(configs, sources)
    templates = request.app.state.web_templates
    response: Response = templates.TemplateResponse(
        request, "mcp_servers.html", {"title": "MCP servers", "servers": servers}
    )
    return response
