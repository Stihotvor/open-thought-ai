"""The Tools page (decision rule 12). Reads the live specs and the stored tools; calls nothing.

The stored rows add the stale marker (follow-up 1 of web-pages). A missing or failing database
only removes the marker: the page still shows the live tools.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import Response

from ..db.settings import DbSettings
from . import queries
from .page_data import Opener, conn_factory, db_settings, live_sources, render
from .views_live import build_tools

router = APIRouter()


def read_stored(settings: DbSettings, opener: Opener) -> list[queries.Row]:
    if settings.database_url is None:
        return []
    try:
        with opener(settings) as conn:
            return queries.stored_tools(conn)
    except HTTPException:
        return []


@router.get("/tools")
def tools(
    request: Request,
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    view = build_tools(live_sources(request), read_stored(db, opener))
    return render(request, "tools.html", "Tools", tools=view)
