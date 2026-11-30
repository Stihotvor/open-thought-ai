"""The Status page (decision rules 8, 9): always 200, the database state is a word."""

import logging

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text
from starlette.responses import Response

from ..config import get_settings
from ..db.settings import DbSettings
from ..mcp.config import load_servers
from .db import db_conn
from .views_live import DB_NOT_CONFIGURED, DB_OK, DB_UNAVAILABLE, build_status

router = APIRouter()
log = logging.getLogger(__name__)


def database_state() -> str:
    settings = DbSettings()  # type: ignore[call-arg]
    if settings.database_url is None:
        return DB_NOT_CONFIGURED
    try:
        with db_conn(settings) as conn:
            conn.execute(text("SELECT 1"))
    except HTTPException:
        return DB_UNAVAILABLE
    except Exception as exc:  # the page must not fail when the database does
        log.error("status database check failed (%s)", type(exc).__name__)
        return DB_UNAVAILABLE
    return DB_OK


@router.get("/")
def status(request: Request) -> Response:
    settings = get_settings()
    sources = getattr(request.app.state, "mcp_sources", [])
    view = build_status(
        settings.pipeline, database_state(), load_servers(settings.mcp_servers_file), sources
    )
    templates = request.app.state.web_templates
    response: Response = templates.TemplateResponse(
        request, "status.html", {"title": "Status", "view": view}
    )
    return response
