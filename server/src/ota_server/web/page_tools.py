"""The Tools page (decision rule 12). Reads the live specs; calls nothing."""

from fastapi import APIRouter, Request
from starlette.responses import Response

from .page_data import live_sources, render
from .views_live import build_tools

router = APIRouter()


@router.get("/tools")
def tools(request: Request) -> Response:
    return render(request, "tools.html", "Tools", tools=build_tools(live_sources(request)))
