"""Shared pieces of the MCP server pages: reads, checks before a save, and the restart notice."""

import logging
from collections.abc import Sequence
from dataclasses import replace

from fastapi import Depends, HTTPException, Request
from sqlalchemy import Connection

from ..config import Settings, model_env
from ..db.mcp_servers import ManagedServer, ServerFields, read_servers
from ..db.settings import DbSettings
from ..mcp.config import McpServerConfig, load_servers
from ..mcp.hooks import ConnectionDenied, ConnectionPolicy
from ..mcp.managed import check_server, managed_configs
from ..mcp.policy import SafeConnectionPolicy
from .auth_deps import recently_authed
from .forms_mcp import McpFormError
from .page_data import Opener, env_settings

log = logging.getLogger(__name__)


def connection_policy(settings: Settings = Depends(env_settings)) -> ConnectionPolicy:
    """The policy of the hub: the same address check and the same secrets."""
    return SafeConnectionPolicy(settings.allowed_hosts, environ=model_env)


def read_managed(db: DbSettings, opener: Opener) -> list[ManagedServer] | None:
    """The managed servers, or None when the database is not there."""
    if db.database_url is None:
        return None
    try:
        with opener(db) as conn:
            return read_servers(conn)
    except HTTPException:
        return None
    except Exception as exc:  # the servers of the file still show
        log.error("mcp servers not read (%s)", type(exc).__name__)
        return None


def restart_needed(
    request: Request, servers: Sequence[ManagedServer], from_file: Sequence[McpServerConfig]
) -> bool:
    """True when the saved servers differ from the ones loaded at startup."""
    loaded = list(getattr(request.app.state, "mcp_managed", ()))
    return managed_configs(servers, from_file) != loaded


def can_edit(request: Request) -> bool:
    """The forms show only while a save would not ask for the password and lose the input."""
    session = getattr(request.state, "session", None)
    return session is not None and recently_authed(request, session)


async def check_address(name: str, fields: ServerFields, policy: ConnectionPolicy) -> None:
    """The rules of a servers file entry, then the address check. Raises McpFormError.

    A missing secret variable is no error here: it goes into .env before the restart."""
    try:
        config = check_server(name, fields, ())
        await policy.before_connect(replace(config, headers={}))
    except ConnectionDenied as exc:
        raise McpFormError(f"the address is not allowed: {exc}") from None
    except ValueError as exc:
        raise McpFormError(str(exc)) from None


def refuse_clash(
    conn: Connection, name: str, fields: ServerFields, servers_file: str, own_id: str = ""
) -> None:
    """422 when another server, on or off, has the name or uses one of the secrets."""
    others = load_servers(servers_file)
    others += [
        McpServerConfig(s.name, s.fields.transport, headers=dict(s.fields.headers))
        for s in read_servers(conn)
        if s.id != own_id
    ]
    try:
        check_server(name, fields, others)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
