"""The MCP servers page (decision rule 11) and the form to add a server.

Servers come from the servers file (read only here) and from the database (managed here). A
change applies after a restart, like the settings. This page opens no MCP connection.
"""

from collections.abc import Mapping

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from ..config import Settings
from ..db.mcp_servers import ManagedServer, ServerFields, add_server
from ..db.settings import DbSettings
from ..mcp.config import load_servers
from ..mcp.policy import SafeConnectionPolicy
from .auth_deps import read_form
from .forms_mcp import McpFormError, parse_server, submitted, text_of
from .mcp_support import (
    can_edit,
    check_address,
    connection_policy,
    read_managed,
    refuse_clash,
    restart_needed,
)
from .page_data import Opener, conn_factory, db_settings, env_settings, live_sources, render
from .views_live import build_mcp_servers
from .views_mcp import build_managed
from .writes import dangerous_deps, write_transaction

router = APIRouter()


def show_page(
    request: Request,
    settings: Settings,
    servers: list[ManagedServer] | None,
    status: int = 200,
    error: str = "",
    values: Mapping[str, str] | None = None,
) -> Response:
    from_file = load_servers(settings.mcp_servers_file)
    sources = live_sources(request)
    return render(
        request,
        "mcp_servers.html",
        "MCP servers",
        status,
        servers=build_mcp_servers(from_file, sources),
        managed=build_managed(servers or (), from_file, sources),
        database=servers is not None,
        restart_needed=servers is not None and restart_needed(request, servers, from_file),
        can_edit=can_edit(request),
        error=error,
        values=values or {},
    )


@router.get("/mcp")
def mcp(
    request: Request,
    settings: Settings = Depends(env_settings),
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    return show_page(request, settings, read_managed(db, opener))


def add(request: Request, name: str, fields: ServerFields, servers_file: str) -> str:
    """One transaction: the clash check, the insert, the audit row. Returns the new id."""
    with write_transaction(request, "mcp_server_added", {"server": name}) as conn:
        refuse_clash(conn, name, fields, servers_file)
        server_id = add_server(conn, name, fields)
        if server_id is None:
            raise HTTPException(status_code=422, detail="duplicate name")
    return server_id


@router.post("/mcp/servers", dependencies=dangerous_deps)
async def add_mcp_server(
    request: Request,
    settings: Settings = Depends(env_settings),
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
    policy: SafeConnectionPolicy = Depends(connection_policy),
) -> Response:
    form = await read_form(request)
    name = text_of(form, "name")
    try:
        fields = parse_server(form)
        await check_address(name, fields, policy)
        server_id = await run_in_threadpool(add, request, name, fields, settings.mcp_servers_file)
    except (McpFormError, HTTPException) as exc:
        if isinstance(exc, HTTPException) and exc.status_code != 422:
            raise
        error = str(exc.detail if isinstance(exc, HTTPException) else exc)
        servers = await run_in_threadpool(read_managed, db, opener)
        return show_page(request, settings, servers, 422, error, submitted(form))
    return RedirectResponse(f"/mcp/servers/{server_id}", status_code=303)
