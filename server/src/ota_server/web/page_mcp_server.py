"""The page of one managed MCP server: change it, turn it off, remove it, allow its tools.

"Check tools" is the only action that connects to the server. It lists the tools and calls none.
The admin then allows tools by the pin of what the page showed, so a tool that changes later is
not admitted (docs/security.md).
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from ..config import Settings, model_env
from ..db.mcp_servers import (
    AllowedTool,
    ManagedServer,
    ServerFields,
    delete_server,
    save_tools,
    set_enabled,
    update_server,
)
from ..db.settings import DbSettings
from ..mcp.config import McpServerConfig, load_servers
from ..mcp.discover import DiscoverError, discover_tools
from ..mcp.managed import check_server
from ..mcp.policy import SafeConnectionPolicy
from ..mcp.port import RawTool
from .auth_deps import read_form
from .forms_mcp import MAX_TOOLS, McpFormError, parse_server, parse_tools, submitted, text_of
from .mcp_support import (
    can_edit,
    check_address,
    connection_policy,
    read_managed,
    refuse_clash,
    restart_needed,
)
from .page_data import Opener, conn_factory, db_settings, env_settings, live_sources, render
from .views_mcp import address, build_managed, build_offered, missing_variables
from .writes import dangerous_deps, unavailable, write_transaction

router = APIRouter()
MAX_CHECKS = 2  # connections of "Check tools" at the same time
CHECK_SLOTS = asyncio.Semaphore(MAX_CHECKS)
PAGE = "/mcp/servers/{server_id}"

Discover = Callable[[McpServerConfig, SafeConnectionPolicy], Awaitable[list[RawTool]]]


def discoverer() -> Discover:
    return discover_tools


class ServerPage:
    """The server of the path and what its page needs. 404 for an unknown server."""

    def __init__(
        self,
        request: Request,
        server_id: uuid.UUID,
        settings: Settings = Depends(env_settings),
        db: DbSettings = Depends(db_settings),
        opener: Opener = Depends(conn_factory),
    ) -> None:
        self.request = request
        self.servers_file = settings.mcp_servers_file
        servers = read_managed(db, opener)
        if servers is None:
            raise unavailable()
        self.all = servers
        found = next((s for s in servers if s.id == str(server_id)), None)
        if found is None:
            raise HTTPException(status_code=404, detail="No such server")
        self.server: ManagedServer = found
        self.url = f"/mcp/servers/{found.id}"

    def show(
        self,
        status: int = 200,
        error: str = "",
        values: Mapping[str, str] | None = None,
        listed: Sequence[RawTool] | None = None,
    ) -> Response:
        server, fields = self.server, self.server.fields
        from_file = load_servers(self.servers_file)
        views = build_managed(self.all, from_file, live_sources(self.request))
        saved = {
            "transport": fields.transport,
            "timeout_s": str(fields.timeout_s),
            "headers": "\n".join(f"{k}: {v}" for k, v in fields.headers.items()),
        }
        listed_names = {tool.name for tool in listed or ()}
        return render(
            self.request,
            "mcp_server.html",
            f"MCP server {server.name}",
            status,
            server=server,
            view=next(view for view in views if view.id == server.id),
            address=address(fields.url),
            missing=missing_variables(fields.headers, model_env()),
            values={**saved, **(values or {})},
            offered=None if listed is None else build_offered(server, listed),
            gone=[t.name for t in server.tools if t.name not in listed_names],
            too_many=len(listed_names) > MAX_TOOLS,
            max_tools=MAX_TOOLS,
            restart_needed=restart_needed(self.request, self.all, from_file),
            can_edit=can_edit(self.request),
            error=error,
        )

    def done(self) -> Response:
        return RedirectResponse(self.url, status_code=303)


@router.get(PAGE)
def mcp_server(page: ServerPage = Depends()) -> Response:
    return page.show()


def change(page: ServerPage, fields: ServerFields) -> None:
    """One transaction. A new address drops the allowed tools: they were seen on the old one."""
    server = page.server
    before, after = vars(server.fields), vars(fields)
    keys = [key for key in after if after[key] != before[key]]
    if not keys:
        return
    detail = {"server": server.name, "keys": ",".join(keys)}
    with write_transaction(page.request, "mcp_server_changed", detail) as conn:
        refuse_clash(conn, server.name, fields, page.servers_file, server.id)
        if not update_server(conn, server.id, fields):
            raise HTTPException(status_code=404, detail="No such server")
        if "url" in keys:
            save_tools(conn, server.id, ())


@router.post(PAGE, dependencies=dangerous_deps)
async def change_mcp_server(
    page: ServerPage = Depends(), policy: SafeConnectionPolicy = Depends(connection_policy)
) -> Response:
    form = await read_form(page.request)
    try:
        fields = parse_server(form, page.server.fields.url)
        await check_address(page.server.name, fields, policy)
        await run_in_threadpool(change, page, fields)
    except McpFormError as exc:
        return page.show(422, str(exc), submitted(form))
    except HTTPException as exc:
        if exc.status_code != 422:
            raise
        return page.show(422, str(exc.detail), submitted(form))
    return page.done()


def switch(page: ServerPage, enabled: bool) -> None:
    detail = {"server": page.server.name, "keys": "on" if enabled else "off"}
    with write_transaction(page.request, "mcp_server_changed", detail) as conn:
        if not set_enabled(conn, page.server.id, enabled):
            raise HTTPException(status_code=404, detail="No such server")


@router.post(PAGE + "/enabled", dependencies=dangerous_deps)
async def switch_mcp_server(page: ServerPage = Depends()) -> Response:
    value = text_of(await read_form(page.request), "enabled")
    if value not in ("on", "off"):
        raise HTTPException(status_code=422, detail="enabled must be on or off")
    await run_in_threadpool(switch, page, value == "on")
    return page.done()


def remove(page: ServerPage) -> None:
    detail = {"server": page.server.name}
    with write_transaction(page.request, "mcp_server_deleted", detail) as conn:
        if not delete_server(conn, page.server.id):
            raise HTTPException(status_code=404, detail="No such server")


@router.post(PAGE + "/delete", dependencies=dangerous_deps)
async def delete_mcp_server(page: ServerPage = Depends()) -> Response:
    await run_in_threadpool(remove, page)
    return RedirectResponse("/mcp", status_code=303)


@router.post(PAGE + "/check", dependencies=dangerous_deps)
async def check_mcp_tools(
    page: ServerPage = Depends(),
    policy: SafeConnectionPolicy = Depends(connection_policy),
    discover: Discover = Depends(discoverer),
) -> Response:
    """Connect once, list the tools and show them with a form to allow them."""
    if CHECK_SLOTS.locked():
        raise unavailable()
    async with CHECK_SLOTS:
        try:
            config = check_server(page.server.name, page.server.fields, ())
            listed = await discover(config, policy)
        except (DiscoverError, ValueError) as exc:
            return page.show(error=str(exc))
    return page.show(listed=listed)


def allow(page: ServerPage, tools: Sequence[AllowedTool]) -> None:
    detail = {
        "server": page.server.name,
        "tools": ",".join(tool.name if tool.confirm else f"{tool.name}!" for tool in tools),
    }
    with write_transaction(page.request, "mcp_tools_changed", detail) as conn:
        save_tools(conn, page.server.id, tools)


@router.post(PAGE + "/tools", dependencies=dangerous_deps)
async def save_mcp_tools(page: ServerPage = Depends()) -> Response:
    try:
        tools = parse_tools(await read_form(page.request))
    except McpFormError as exc:
        return page.show(422, str(exc))
    await run_in_threadpool(allow, page, tools)
    return page.done()
