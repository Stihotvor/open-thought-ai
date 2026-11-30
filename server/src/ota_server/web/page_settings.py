"""The Settings page. T1 holds a stub; a later task fills it."""

from fastapi import APIRouter, Request
from starlette.responses import Response

router = APIRouter()


@router.get("/settings")
def settings(request: Request) -> Response:
    templates = request.app.state.web_templates
    response: Response = templates.TemplateResponse(request, "base.html", {"title": "Settings"})
    return response
