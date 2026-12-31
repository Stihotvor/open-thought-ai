"""The Status page (decision rules 8, 9): always 200, the database state is a word."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import Response

from ..config import Settings
from ..db.settings import DbSettings
from ..mcp.config import load_servers
from . import queries
from .page_data import Opener, conn_factory, db_settings, env_settings, live_sources, render
from .views_live import DB_NOT_CONFIGURED, DB_OK, DB_UNAVAILABLE, MEMORY_OFF, build_status

router = APIRouter()
log = logging.getLogger(__name__)


def database_state(db: DbSettings, opener: Opener) -> str:
    if db.database_url is None:
        return DB_NOT_CONFIGURED
    try:
        with opener(db) as conn:
            queries.ping(conn)
    except HTTPException:
        return DB_UNAVAILABLE
    except Exception as exc:  # the page must not fail when the database does
        log.error("status database check failed (%s)", type(exc).__name__)
        return DB_UNAVAILABLE
    return DB_OK


@router.get("/")
def status(
    request: Request,
    settings: Settings = Depends(env_settings),
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    view = build_status(
        settings.pipeline,
        database_state(db, opener),
        [
            *load_servers(settings.mcp_servers_file),
            *getattr(request.app.state, "mcp_managed", ()),
        ],
        live_sources(request),
        getattr(getattr(request.app.state, "memory", None), "state", MEMORY_OFF),
    )
    return render(request, "status.html", "Status", view=view)
