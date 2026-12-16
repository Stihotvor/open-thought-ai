"""The Tools page (decision rule 12). Reads the live specs and the stored tools; calls nothing.

The stored rows add the stale marker (follow-up 1 of web-pages). A missing or failing database
only removes the marker: the page still shows the live tools.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from ..db.settings import DbSettings
from ..hub.types import SEP
from . import queries
from .page_data import Opener, conn_factory, db_settings, live_sources, render
from .views_live import build_tools
from .writes import dangerous_deps, write_transaction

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


def remove(request: Request, tool_id: str, live_names: frozenset[str]) -> None:
    """One transaction: the live check, the SQL delete, the audit row. 409 or 404 roll back."""
    with write_transaction(request, "tool_deleted", {"tool_id": tool_id}) as conn:
        names = queries.tool_names(conn, tool_id)
        if names is not None and f"{names[0]}{SEP}{names[1]}" in live_names:
            raise HTTPException(status_code=409, detail="Tool is live")
        if not queries.delete_stale_tool(conn, tool_id):
            raise HTTPException(status_code=404, detail="No stale tool")


@router.post("/tools/{tool_id}/delete", dependencies=dangerous_deps)
async def delete_tool(request: Request, tool_id: uuid.UUID) -> Response:
    """Delete a stale stored tool.

    The SQL age check (not seen for STALE_DAYS, not the device row) is the main guard and
    ignores the form. The live check against the in-memory sources is a second check.
    """
    live = frozenset(spec.full_name for source in live_sources(request) for spec in source.specs())
    await run_in_threadpool(remove, request, str(tool_id), live)
    return RedirectResponse("/tools", status_code=303)
