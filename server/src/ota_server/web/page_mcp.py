"""The MCP servers page (decision rule 11). No connection is opened."""

from fastapi import APIRouter, Depends, Request
from starlette.responses import Response

from ..config import Settings
from ..mcp.config import load_servers
from .page_data import env_settings, live_sources, render
from .views_live import build_mcp_servers

router = APIRouter()


@router.get("/mcp")
def mcp(request: Request, settings: Settings = Depends(env_settings)) -> Response:
    configs = load_servers(settings.mcp_servers_file)
    servers = build_mcp_servers(configs, live_sources(request))
    return render(request, "mcp_servers.html", "MCP servers", servers=servers)
