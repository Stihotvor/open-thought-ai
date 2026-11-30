"""The Tools page (decision rule 12). Reads the live specs; calls nothing."""

from fastapi import APIRouter, Request
from starlette.responses import Response

from .views_live import build_tools

router = APIRouter()


@router.get("/tools")
def tools(request: Request) -> Response:
    rows = build_tools(getattr(request.app.state, "mcp_sources", []))
    templates = request.app.state.web_templates
    response: Response = templates.TemplateResponse(
        request, "tools.html", {"title": "Tools", "tools": rows}
    )
    return response
