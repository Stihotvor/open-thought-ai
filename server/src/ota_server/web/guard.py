"""The one access check of the web pages (decision rule 4)."""

from ipaddress import ip_address
from typing import Any

from fastapi import HTTPException, Request
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from .client import client_info


def peer_allowed(client: Any, allowed: Any) -> bool:
    """True when the TCP peer is in the allowlist. Never reads X-Forwarded-For."""
    if client is None:
        return False
    try:
        if isinstance(client, str):
            return ip_address(client) in allowed
        return ip_address(client[0] if isinstance(client, tuple) else client.host) in allowed
    except ValueError:
        return False


def admin_guard(request: Request) -> None:
    """404 unless the client (the forwarded address, for a trusted peer) is in the allowlist."""
    state = request.app.state
    ip = client_info(request, getattr(state, "web_trusted_proxies", ())).ip
    if not peer_allowed(ip, state.web_allowed_clients):
        raise HTTPException(status_code=404)


class GuardedStaticFiles(StaticFiles):
    """Static files for allowlisted peers only; no session needed (decision rule 5)."""

    async def get_response(self, path: str, scope: Scope) -> Any:
        state = scope["app"].state
        ip = client_info(scope, getattr(state, "web_trusted_proxies", ())).ip
        if not peer_allowed(ip, state.web_allowed_clients):
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)
